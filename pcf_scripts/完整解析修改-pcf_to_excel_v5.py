import os
from collections import defaultdict

import pandas as pd

import pcf_rule_table as rule_table
import rename_pcf_files_v5 as parser


EXCEL_FILE = 'PCF材料段输出信息.xlsx'
UPPER_SHEET = '上端数据读取'
LOWER_SHEET = '下端数据读取'
EXCLUDE_VALUE = 'EXCLUDE'
STRUCTURE_CHECKLIST_FILE = 'PCF结构操作清单_v5.txt'


def normalize_text(value):
    if pd.isna(value):
        return ''
    return parser.normalize_whitespace(str(value))


def normalize_description_key(value):
    return ''.join(normalize_text(value).split())


def normalize_code(value):
    return normalize_text(value)


def normalize_number_text(value):
    if pd.isna(value) or value is None:
        return ''
    try:
        number = float(value)
    except (TypeError, ValueError):
        return normalize_text(value)
    if number.is_integer():
        return str(int(number))
    return str(number)


def normalize_quantity(value):
    if pd.isna(value) or value is None or normalize_text(value) == '':
        return ''
    try:
        return f"{float(value):.3f}"
    except (TypeError, ValueError):
        return normalize_text(value)


def has_meaningful_value(value):
    text = normalize_text(value)
    return bool(text) and text.lower() != 'nan'


def load_reference_sheet(sheet_name):
    df = pd.read_excel(EXCEL_FILE, sheet_name=sheet_name, engine='openpyxl')
    if '修改后材料代码' not in df.columns:
        df['修改后材料代码'] = ''
    return df.fillna('')


def get_section_boundaries(lines):
    pipeline_idx = None
    materials_idx = None

    for index, line in enumerate(lines):
        stripped = line.strip()
        if pipeline_idx is None and stripped.startswith('PIPELINE-REFERENCE'):
            pipeline_idx = index
        if stripped == 'MATERIALS':
            materials_idx = index
            break

    if pipeline_idx is None:
        pipeline_idx = 0
    if materials_idx is None:
        materials_idx = len(lines)

    component_start = materials_idx
    for index in range(pipeline_idx + 1, materials_idx):
        line = lines[index]
        stripped = line.strip()
        if not stripped:
            continue

        keyword = stripped.split(None, 1)[0]
        if line.startswith(' ') or rule_table.is_header_field_name(keyword):
            continue

        component_start = index
        break

    return component_start, materials_idx


def split_component_blocks_with_ranges(component_lines):
    blocks = []
    current_lines = []
    current_start = None

    for index, line in enumerate(component_lines):
        if parser.is_component_start(line):
            if current_lines:
                blocks.append({
                    'start': current_start,
                    'end': index,
                    'lines': current_lines,
                })
            current_lines = [line]
            current_start = index
        elif current_lines:
            current_lines.append(line)

    if current_lines:
        blocks.append({
            'start': current_start,
            'end': len(component_lines),
            'lines': current_lines,
        })

    return blocks


def parse_upper_block_metadata(block_lines):
    component_type = block_lines[0].strip() if block_lines else ''
    expected_prefix = rule_table.get_expected_code_prefix(component_type)
    metadata = {
        'component_type': component_type,
        'uci': '',
        'material_list': '',
        'material_identifier': '',
        'is_exclude': False,
        'expected_code_prefix': expected_prefix,
        'has_expected_code_line': False,
        'code_value': '',
    }

    for raw_line in block_lines[1:]:
        stripped = raw_line.strip()
        if not stripped:
            continue

        parts = stripped.split(None, 1)
        key = parts[0]
        value = parts[1].strip() if len(parts) > 1 else ''

        if key == 'UCI':
            metadata['uci'] = value
        elif key == 'MATERIAL-IDENTIFIER':
            metadata['material_identifier'] = value
        elif key == 'MATERIAL-LIST':
            metadata['material_list'] = value
            metadata['is_exclude'] = normalize_text(value).upper() == EXCLUDE_VALUE
        elif key == expected_prefix:
            metadata['has_expected_code_line'] = True
            metadata['code_value'] = value

    return metadata


def attach_unit_name(records, file_path):
    unit_name = parser.get_unit_name(file_path)
    for record in records:
        record['单元号'] = unit_name
    return records


def build_upper_key(record, use_unit):
    key_parts = []
    if use_unit:
        key_parts.append(normalize_text(record.get('单元号', '')))
    key_parts.extend([
        normalize_text(record.get('管线号', '')),
        normalize_text(record.get('材料名称', '')),
        normalize_text(record.get('点位数量', '')),
        normalize_text(record.get('点位类型签名', '')),
        normalize_text(record.get('坐标签名', '')),
        normalize_text(record.get('点位签名', '')),
        normalize_text(record.get('规格', '')),
        normalize_code(record.get('材料代码', '')),
        normalize_description_key(record.get('材料描述', '')),
        normalize_text(record.get('壁厚等级', '')),
        normalize_number_text(record.get('压力等级', '')),
        normalize_text(record.get('材质', '')),
        normalize_text(record.get('材料清单', '')),
        normalize_quantity(record.get('数量', '')),
        normalize_text(record.get('单位', '')),
    ])
    return tuple(key_parts)


def build_lower_key(record, use_unit):
    key_parts = []
    if use_unit:
        key_parts.append(normalize_text(record.get('单元号', '')))
    key_parts.extend([
        normalize_text(record.get('管线号', '')),
        normalize_text(record.get('材料名称', '')),
        normalize_code(record.get('材料代码', '')),
        normalize_description_key(record.get('材料描述', '')),
        normalize_text(record.get('壁厚等级', '')),
        normalize_number_text(record.get('压力等级', '')),
        normalize_text(record.get('材质', '')),
        normalize_text(record.get('材料清单', '')),
    ])
    return tuple(key_parts)


def build_reference_lookup(df, key_builder, use_unit):
    lookup = defaultdict(list)
    for _, row in df.iterrows():
        row_dict = row.to_dict()
        key = key_builder(row_dict, use_unit)
        lookup[key].append(row_dict)
    return lookup


def build_upper_to_lower_sync_lookup(upper_df, use_unit):
    grouped_codes = defaultdict(list)

    for _, row in upper_df.iterrows():
        row_dict = row.to_dict()
        new_code = normalize_code(row_dict.get('修改后材料代码', ''))
        if not has_meaningful_value(new_code):
            continue

        lower_description = normalize_text(row_dict.get('材料描述', ''))

        pseudo_lower = {
            '单元号': row_dict.get('单元号', ''),
            '管线号': row_dict.get('管线号', ''),
            '材料代码': row_dict.get('材料代码', ''),
            '材料描述': lower_description,
            '壁厚等级': row_dict.get('壁厚等级', ''),
            '压力等级': row_dict.get('压力等级', ''),
            '材质': row_dict.get('材质', ''),
            '材料清单': row_dict.get('材料清单', ''),
            '材料名称': parser.infer_material_name_from_lower(
                lower_description,
                row_dict.get('材料代码', ''),
            ),
        }
        key = build_lower_key(pseudo_lower, use_unit)
        grouped_codes[key].append(new_code)

    sync_lookup = {}
    ambiguous_keys = []

    for key, codes in grouped_codes.items():
        unique_codes = []
        seen = set()
        for code in codes:
            normalized = normalize_code(code)
            if normalized not in seen:
                seen.add(normalized)
                unique_codes.append(normalized)
        if len(unique_codes) == 1:
            sync_lookup[key] = unique_codes[0]
        elif len(unique_codes) > 1:
            ambiguous_keys.append((key, unique_codes))

    return sync_lookup, ambiguous_keys


def pop_reference_row(lookup, key):
    rows = lookup.get(key)
    if not rows:
        return None
    return rows.pop(0)


def format_structure_operation(operation):
    parts = [
        f"文件={operation.get('file_path', '')}",
        f"操作={operation.get('action', '')}",
    ]
    for field in ('component_type', 'material_name', 'spec', 'uci', 'reason', 'expected_code_prefix', 'header_value'):
        value = normalize_text(operation.get(field, ''))
        if value:
            parts.append(f"{field}={value}")
    return ' | '.join(parts)


def write_structure_checklist(operations, output_path):
    lines = ['PCF V5 结构操作清单', '']
    if not operations:
        lines.append('本次未发生结构性操作。')
    else:
        for index, operation in enumerate(operations, start=1):
            lines.append(f"{index}. {format_structure_operation(operation)}")
    with open(output_path, 'w', encoding='utf-8') as file:
        file.write('\n'.join(lines))


def write_pcf_text(file_path, lines, original_encoding):
    text = '\n'.join(lines)
    try:
        with open(file_path, 'w', encoding=original_encoding or 'utf-8') as file:
            file.write(text)
        return original_encoding or 'utf-8'
    except UnicodeEncodeError as exc:
        print(f"编码错误 {file_path}: {exc}")
        try:
            with open(file_path, 'w', encoding='utf-8') as file:
                file.write(text)
            return 'utf-8'
        except Exception as exc2:
            print(f"UTF-8编码写入失败 {file_path}: {exc2}")
            with open(file_path, 'w', encoding='utf-8', errors='ignore') as file:
                file.write(text)
            return 'utf-8(ignore)'


def replace_code_line(line, new_code, prefix):
    indent = line[:len(line) - len(line.lstrip())]
    if has_meaningful_value(new_code):
        return f"{indent}{prefix}    {new_code}"
    return f"{indent}{prefix}"


def resolve_header_piping_spec_value(lines):
    """Resolve the header PIPING-SPEC value from header first, then component blocks."""
    updated_lines = list(lines)
    component_start, materials_idx = get_section_boundaries(updated_lines)
    header_end = component_start
    component_lines = updated_lines[component_start:materials_idx]

    header_index = None
    header_indent = ''
    for index in range(header_end):
        stripped = updated_lines[index].strip()
        if stripped.startswith('PIPING-SPEC'):
            header_index = index
            header_indent = updated_lines[index][:len(updated_lines[index]) - len(updated_lines[index].lstrip())]
            parts = stripped.split(None, 1)
            if len(parts) > 1 and parts[1].strip():
                return updated_lines, False, parts[1].strip()
            break

    component_spec = ''
    for raw_line in component_lines:
        if not raw_line.startswith(' '):
            continue
        stripped = raw_line.strip()
        if not stripped.startswith('PIPING-SPEC'):
            continue
        parts = stripped.split(None, 1)
        if len(parts) > 1 and parts[1].strip():
            component_spec = parts[1].strip()
            break

    target_value = component_spec or 'UNDEFINED'
    target_line = f"{header_indent}PIPING-SPEC    {target_value}" if header_indent else f"PIPING-SPEC    {target_value}"

    if header_index is not None:
        if updated_lines[header_index] == target_line:
            return updated_lines, False, target_value
        updated_lines[header_index] = target_line
        return updated_lines, True, target_value

    insert_at = header_end
    for index in range(header_end):
        stripped = updated_lines[index].strip()
        if stripped.startswith('PIPELINE-REFERENCE'):
            insert_at = index + 1
            break
    updated_lines.insert(insert_at, target_line)
    return updated_lines, True, target_value


def find_component_code_insert_index(block_lines, prefix):
    """Find a stable insertion point for a missing ITEM-CODE/BOLT-ITEM-CODE line."""
    priority_prefixes = {
        'ITEM-DESCRIPTION',
        'BOLT-ITEM-DESCRIPTION',
        'DESCRIPTION',
        'FABRICATION-ITEM',
        'ERECTION-ITEM',
        'MATERIAL-IDENTIFIER',
        'PIPING-SPEC',
        'COMPONENT-ATTRIBUTE',
        'WEIGHT',
    }

    fallback_index = 1
    for index, line in enumerate(block_lines[1:], start=1):
        stripped = line.strip()
        if not stripped:
            continue

        if (
            stripped.startswith(('END-POINT', 'BRANCH1-POINT', 'CENTRE-POINT', 'CO-ORDS', 'SKEY'))
            or stripped == 'TAP-CONNECTION'
        ):
            fallback_index = index + 1
            continue

        if stripped.startswith(tuple(priority_prefixes)):
            return index

        if stripped.startswith(('ITEM-CODE', 'BOLT-ITEM-CODE')):
            return index

    return min(fallback_index, len(block_lines))


def upsert_component_code_line(block_lines, component, new_code):
    """Replace an existing code line or insert a missing one for non-WELD components."""
    if component['源组件类型'] == 'WELD':
        return block_lines, False, 'skip'

    prefix = 'BOLT-ITEM-CODE' if component['源组件类型'] == 'BOLT' else 'ITEM-CODE'

    for index, line in enumerate(block_lines):
        if line.strip().startswith(prefix):
            current_code = normalize_code(component.get('材料代码', ''))
            if not has_meaningful_value(new_code) or new_code == current_code:
                return block_lines, False, 'unchanged'
            updated = list(block_lines)
            updated[index] = replace_code_line(line, new_code, prefix)
            return updated, True, 'replaced'

    updated = list(block_lines)
    insert_at = find_component_code_insert_index(updated, prefix)
    updated.insert(insert_at, f"    {prefix}    {new_code}")
    return updated, True, 'inserted'


def parse_materials_section_with_positions(file_path, pcf_data):
    materials_lines = pcf_data['materials_lines']
    pipeline_ref = pcf_data['pipeline_ref']

    results = []
    pending_codes = []
    pending_groups = []
    current_group = None

    def ensure_group():
        nonlocal current_group
        if current_group is None:
            current_group = defaultdict(list)
            current_group['_meta'] = {}
            pending_groups.append(current_group)
        return current_group

    def flush_entries():
        nonlocal pending_codes, pending_groups, current_group
        if not pending_codes and not pending_groups:
            return

        groups = pending_groups
        if not groups:
            groups = []

        if len(groups) == 1 and len(pending_codes) > 1:
            original_group = groups[0]
            groups = []
            for _ in pending_codes:
                cloned = defaultdict(list)
                for key, value in original_group.items():
                    if key == '_meta':
                        cloned['_meta'] = dict(value)
                    elif isinstance(value, list):
                        cloned[key] = list(value)
                    else:
                        cloned[key] = value
                groups.append(cloned)

        max_len = max(len(pending_codes), len(groups))
        for index in range(max_len):
            outer = pending_codes[index] if index < len(pending_codes) else {'code': '', 'line_index': None}
            group = groups[index] if index < len(groups) else defaultdict(list)
            meta = group.get('_meta', {})

            nested_code_values = group.get('ITEM-CODE', [])
            nested_code = parser.join_unique_fragments(nested_code_values) if nested_code_values else ''
            actual_code = parser.normalize_whitespace(nested_code or outer['code'])
            description = parser.join_unique_fragments(group.get('DESCRIPTION', []))

            entry = {
                '管线号': pipeline_ref,
                '材料代码': actual_code,
                '材料描述': description,
                '壁厚等级': '',
                '压力等级': '',
                '材质': '',
                '材料名称': parser.infer_material_name_from_lower(description, actual_code),
                '原始字段': {},
                'code_line_index': meta.get('item_code_line_index', outer.get('line_index')),
            }

            for key, value in group.items():
                if key in {'DESCRIPTION', 'ITEM-CODE', '_meta'}:
                    continue
                entry['原始字段'][key] = parser.join_unique_fragments(value) if isinstance(value, list) else parser.normalize_whitespace(value)

            parser.map_material_user_fields(entry)
            entry['材料名称'] = entry['材料名称'] or parser.infer_material_name_from_lower(entry['材料描述'], entry['材料代码'])
            results.append(entry)

        pending_codes = []
        pending_groups = []
        current_group = None

    for line_index, raw_line in enumerate(materials_lines):
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            continue

        outer_key = ''
        if not line.startswith(' '):
            parts = stripped.split(None, 1)
            outer_key = parts[0] if parts else ''

        if outer_key in {'ITEM-CODE', 'MATERIAL-IDENTIFIER'}:
            code = parser.normalize_whitespace(stripped.split(outer_key, 1)[1])
            if pending_codes and pending_groups:
                flush_entries()
            pending_codes.append({'code': code, 'line_index': line_index})
            continue

        if line.startswith(' ') and pending_codes:
            parts = stripped.split(None, 1)
            key = parts[0]
            value = parts[1].strip() if len(parts) > 1 else ''

            if key == 'DESCRIPTION':
                if current_group and current_group.get('DESCRIPTION') and len([k for k in current_group.keys() if k != '_meta']) > 1:
                    current_group = None
                ensure_group()['DESCRIPTION'].append(value)
            elif key == 'ITEM-CODE':
                if current_group and current_group.get('ITEM-CODE'):
                    current_group = None
                group = ensure_group()
                group['ITEM-CODE'].append(value)
                group['_meta']['item_code_line_index'] = line_index
            else:
                group = ensure_group()
                if key in group and key != 'DESCRIPTION':
                    current_group = None
                    group = ensure_group()
                group[key].append(value)

    flush_entries()
    return results


def update_upper_component_codes(file_path, pcf_data, component_lines, reference_lookup, use_unit):
    block_infos = split_component_blocks_with_ranges(component_lines)
    block_component_pairs = []

    for block_index, block_info in enumerate(block_infos):
        component_type = block_info['lines'][0].strip()
        metadata = parse_upper_block_metadata(block_info['lines'])
        if rule_table.is_non_material_block_type(component_type):
            block_component_pairs.append((block_index, block_info, None, metadata))
            continue

        component = parser.parse_component_block(
            block_info['lines'],
            pcf_data['pipeline_ref'],
            pcf_data['header_meta'],
        )
        block_component_pairs.append((block_index, block_info, component, metadata))

    components = [component for _, _, component, _ in block_component_pairs if component is not None]
    parser.finalize_component_specs(components, pcf_data['lines'])
    attach_unit_name(components, file_path)

    updated_component_lines = []
    modified = False
    structure_operations = []

    for block_index, block_info, component, metadata in block_component_pairs:
        block_lines = list(block_info['lines'])
        if component is None:
            updated_component_lines.extend(block_lines)
            continue

        key = build_upper_key(component, use_unit)
        matched_row = pop_reference_row(reference_lookup, key)
        new_code = ''
        if matched_row is not None:
            new_code = normalize_code(matched_row.get('修改后材料代码', ''))
        if not metadata.get('has_expected_code_line') and has_meaningful_value(metadata.get('material_identifier', '')):
            updated_component_lines.extend(block_lines)
            continue
        if not has_meaningful_value(new_code) and has_meaningful_value(component.get('材料代码', '')):
            updated_component_lines.extend(block_lines)
            continue

        block_lines, changed, action = upsert_component_code_line(
            block_lines,
            component,
            new_code,
        )
        if not changed:
            updated_component_lines.extend(block_lines)
            continue

        modified = True
        target_code = new_code if has_meaningful_value(new_code) else '(空)'
        action_text = '补充' if action == 'inserted' else '更新'
        if action == 'inserted':
            structure_operations.append({
                'file_path': file_path,
                'action': '补充材料代码行',
                'reason': '上端材料块缺少材料代码字段',
                'component_type': component.get('源组件类型', ''),
                'material_name': component.get('材料名称', ''),
                'spec': component.get('规格', ''),
                'uci': metadata.get('uci', ''),
                'expected_code_prefix': 'BOLT-ITEM-CODE' if component.get('源组件类型', '') == 'BOLT' else 'ITEM-CODE',
            })
        print(
            f"{action_text}上端材料代码: 单元号={component.get('单元号', '')}, "
            f"管线号={component.get('管线号', '')}, 材料={component.get('材料名称', '')}, "
            f"规格={component.get('规格', '')}, {component.get('材料代码', '')} -> {target_code}"
        )
        updated_component_lines.extend(block_lines)

    return updated_component_lines, modified, structure_operations


def update_lower_material_codes(file_path, pcf_data, materials_lines, reference_lookup, sync_lookup, use_unit):
    lower_entries = attach_unit_name(parse_materials_section_with_positions(file_path, pcf_data), file_path)
    updated_materials_lines = list(materials_lines)
    modified = False

    for entry in lower_entries:
        key = build_lower_key(entry, use_unit)
        matched_row = pop_reference_row(reference_lookup, key)
        new_code = ''
        if matched_row is not None:
            new_code = normalize_code(matched_row.get('修改后材料代码', ''))
        if not has_meaningful_value(new_code):
            new_code = normalize_code(sync_lookup.get(key, ''))
        if not has_meaningful_value(new_code) or new_code == normalize_code(entry.get('材料代码', '')):
            continue

        line_index = entry.get('code_line_index')
        if line_index is None or line_index >= len(updated_materials_lines):
            continue

        updated_materials_lines[line_index] = replace_code_line(updated_materials_lines[line_index], new_code, 'ITEM-CODE')
        modified = True
        print(
            f"更新下端材料代码: 单元号={entry.get('单元号', '')}, "
            f"管线号={entry.get('管线号', '')}, 材料={entry.get('材料名称', '')}, "
            f"原代码={entry.get('材料代码', '')} -> {new_code}"
        )

    return updated_materials_lines, modified


def update_pcf_file(file_path, upper_lookup, lower_lookup, lower_sync_lookup, use_unit):
    text, encoding = parser.read_pcf_text(file_path)
    if text is None:
        return False, []

    lines = text.splitlines()
    lines, header_modified, header_piping_spec = resolve_header_piping_spec_value(lines)
    pcf_data = parser.load_pcf_structure(file_path)
    if pcf_data is None:
        return False, []

    component_start, materials_idx = get_section_boundaries(lines)
    component_lines = lines[component_start:materials_idx]
    materials_lines = lines[materials_idx + 1:] if materials_idx < len(lines) else []

    updated_component_lines, upper_modified, structure_operations = update_upper_component_codes(
        file_path,
        pcf_data,
        component_lines,
        upper_lookup,
        use_unit,
    )

    updated_materials_lines, lower_modified = update_lower_material_codes(
        file_path,
        pcf_data,
        materials_lines,
        lower_lookup,
        lower_sync_lookup,
        use_unit,
    )

    if not upper_modified and not lower_modified and not header_modified:
        print(f"文件无需更新: {file_path}")
        return False, []

    output_lines = []
    output_lines.extend(lines[:component_start])
    output_lines.extend(updated_component_lines)
    if materials_idx < len(lines):
        output_lines.append(lines[materials_idx])
        output_lines.extend(updated_materials_lines)

    used_encoding = write_pcf_text(file_path, output_lines, encoding)

    if header_modified:
        structure_operations.append({
            'file_path': file_path,
            'action': '补充头部字段',
            'reason': '头部缺少或缺空PIPING-SPEC',
            'header_value': f'PIPING-SPEC={header_piping_spec}',
        })
        print(f"补充头部 PIPING-SPEC: {file_path} -> {header_piping_spec}")
    print(f"成功写回文件: {file_path} (编码: {used_encoding})")
    return True, structure_operations


def main():
    if not os.path.exists(EXCEL_FILE):
        print(f"未找到 Excel 文件: {EXCEL_FILE}")
        return

    try:
        upper_df = load_reference_sheet(UPPER_SHEET)
        lower_df = load_reference_sheet(LOWER_SHEET)
    except Exception as exc:
        print(f"读取 Excel 失败: {exc}")
        return

    use_unit = '单元号' in upper_df.columns or '单元号' in lower_df.columns
    upper_lookup = build_reference_lookup(upper_df, build_upper_key, use_unit)
    lower_lookup = build_reference_lookup(lower_df, build_lower_key, use_unit)
    lower_sync_lookup, ambiguous_lower_sync = build_upper_to_lower_sync_lookup(upper_df, use_unit)

    if ambiguous_lower_sync:
        print(f"检测到 {len(ambiguous_lower_sync)} 组上端改码无法唯一同步到下端，将跳过这些下端回写。")

    pcf_files = parser.discover_pcf_files('.')
    if not pcf_files:
        print('当前目录及其子目录下没有找到PCF文件')
        return

    print(f"找到 {len(pcf_files)} 个PCF文件")

    success_count = 0
    modified_count = 0
    all_structure_operations = []

    for file_path in pcf_files:
        print(f"\n开始处理文件: {file_path}")
        try:
            modified, structure_operations = update_pcf_file(
                file_path,
                upper_lookup,
                lower_lookup,
                lower_sync_lookup,
                use_unit,
            )
            success_count += 1
            if modified:
                modified_count += 1
            all_structure_operations.extend(structure_operations)
        except Exception as exc:
            print(f"处理文件失败: {file_path}, 错误: {exc}")

    write_structure_checklist(all_structure_operations, STRUCTURE_CHECKLIST_FILE)
    print(f"结构操作清单已生成: {STRUCTURE_CHECKLIST_FILE}")
    print(f"\n处理完成: 成功处理 {success_count} 个文件，实际写回 {modified_count} 个文件")


if __name__ == '__main__':
    main()
