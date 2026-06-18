"""
文件读取服务
提供读取和处理文件内容的服务
"""
import os
import importlib.util
import pandas as pd
import re
import chardet  # 用于检测文件编码
import shutil
import math
from decimal import Decimal, InvalidOperation
from datetime import datetime
from pathlib import Path


def load_process_idf_to_excel_module():
    """加载同目录下带日期后缀的解析脚本。"""
    module_path = Path(__file__).resolve().with_name("process_idf_to_excel-260417.py")
    spec = importlib.util.spec_from_file_location("process_idf_to_excel_260417", module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载解析脚本: {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


process_idf_to_excel = load_process_idf_to_excel_module()

# 常量定义
MATERIAL_CODE_PREFIX = "-20 "
CONTINUATION_PREFIX = "-1 "
END_MARKER = "999"
DEFAULT_ENCODING = 'utf-8'

def normalize_material_code(value):
    """
    统一材料代码的类型与格式，避免 Excel 里纯数字材料代码被读成 float
    导致与 IDF 文件中的字符串代码无法匹配。

    返回:
      - str: 可用于匹配的材料代码
      - None: 空值/NaN
    """
    try:
        if value is None or (isinstance(value, float) and math.isnan(value)):
            return None
        # pandas 的 NaN/NA 判断
        if pd.isna(value):
            return None
    except Exception:
        # 若 pd.isna 不可用或 value 类型异常，忽略
        pass

    # 数字类型：优先保留整数表现形式（去掉 .0）
    if isinstance(value, (int,)):
        return str(value).strip()
    if isinstance(value, float):
        if float(int(value)) == value:
            return str(int(value))
        # 非整型浮点：避免科学计数法，去掉无意义尾零
        s = format(value, "f").rstrip("0").rstrip(".")
        return s.strip()

    # 其他类型：转字符串并清理
    s = str(value)
    # 清理常见“不可见空白/全角空白”，避免看起来一样但匹配失败
    s = (
        s.replace("\u00A0", " ")  # NBSP
         .replace("\u2007", " ")  # Figure space
         .replace("\u202F", " ")  # Narrow no-break space
         .replace("\u3000", " ")  # Ideographic space
         .replace("\u200B", "")   # Zero-width space
    ).strip()
    if s == "" or s.lower() in {"nan", "none", "<na>"}:
        return None
    # 常见情况：'12345.0' -> '12345'
    if re.fullmatch(r"\d+\.0", s):
        s = s[:-2]
    # 常见情况：Excel 以“文本”存了科学计数法，如 '7.3014549454E+10'
    sci = s.replace(",", "")  # 允许 '7,301E+3' 这类（极少见）
    if re.fullmatch(r"[+-]?\d+(\.\d+)?[eE][+-]?\d+", sci):
        try:
            d = Decimal(sci)
            # 只接受能还原为整数的情况（材料码通常应为整数串）
            if d == d.to_integral_value():
                return str(int(d))
            # 非整数则按普通字符串返回（保守）
        except (InvalidOperation, ValueError, OverflowError):
            pass
    return s

def backup_excel_file(excel_path):
    """备份Excel文件到backup文件夹"""
    try:
        # 创建backup文件夹
        backup_dir = "backup"
        if not os.path.exists(backup_dir):
            os.makedirs(backup_dir)
            print(f"创建备份文件夹: {backup_dir}")
        
        # 生成备份文件名
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        original_filename = os.path.basename(excel_path)
        backup_filename = f"{original_filename}.backup_{timestamp}"
        backup_path = os.path.join(backup_dir, backup_filename)
        
        # 复制文件到备份目录
        shutil.copy2(excel_path, backup_path)
        print(f"Excel文件已备份: {backup_path}")
        return backup_path
    except Exception as e:
        print(f"备份Excel文件失败: {e}")
        return None

def restore_excel_file(excel_path, backup_path):
    """恢复Excel文件"""
    try:
        if backup_path and os.path.exists(backup_path):
            shutil.copy2(backup_path, excel_path)
            print(f"Excel文件已恢复: {excel_path}")
            return True
    except Exception as e:
        print(f"恢复Excel文件失败: {e}")
    return False

def get_duplicate_sequence_data(df_sub):
    """获取重复序号的数据"""
    duplicate_sequence_rows = []
    
    # 找出重复的序号值
    sequence_counts = df_sub['序号'].value_counts()
    duplicate_sequences = sequence_counts[sequence_counts > 1].index.tolist()
    
    # 获取所有序号重复的行
    for seq in duplicate_sequences:
        duplicate_rows = df_sub[df_sub['序号'] == seq]
        duplicate_sequence_rows.extend(duplicate_rows.to_dict('records'))
    
    return duplicate_sequence_rows

def create_spec_mapping(coordinate_data_line_list, duplicate_sequence_rows, space_map, max_sequence):
    """创建规格映射"""
    # 创建duplicate_sequence_rows的快速查找集合
    duplicate_lookup = set()
    for row in duplicate_sequence_rows:
        key = (row['序号'], str(row['规格']))
        duplicate_lookup.add(key)
    
    # 存储每个序号规格组合对应的最终序号
    sequence_spec_mapping = {}  # 修正规格的映射
    update_spec_mapping = {}    # 未修正规格的映射
    
    next_sequence = max_sequence + 1
    
    for coordinate_data in coordinate_data_line_list:
        material_index = coordinate_data['material_index']
        if str(material_index) == '0':
            continue
        
        # idf文件中坐标行规格
        spec_value = coordinate_data['spec']
        # 从 space_map 获取修正后的规格
        adjusted_spec_value = space_map.get(coordinate_data['line_number'], spec_value)
        
        # 检查当前项目是否在重复序号列表中
        lookup_key = (material_index, str(adjusted_spec_value))
        
        if lookup_key in duplicate_lookup:
            final_sequence = -1  # Default value
            # 检查这个序号规格组合是否已经分配过最终序号
            if lookup_key not in sequence_spec_mapping:
                # 检查是否有相同序号但不同规格的组合已经存在
                same_sequence_exists = False
                for existing_key in sequence_spec_mapping.keys():
                    existing_seq, existing_spec = existing_key
                    if str(existing_seq) == str(material_index):
                        same_sequence_exists = True
                        break
                
                if same_sequence_exists:
                    # 相同序号但不同规格，分配新序号
                    final_sequence = next_sequence
                    next_sequence += 1
                else:
                    # 第一次遇到这个序号，保持原序号
                    final_sequence = material_index
                
                sequence_spec_mapping[lookup_key] = final_sequence
            else:
                final_sequence = sequence_spec_mapping[lookup_key]

            # 填充未修正规格的映射
            unadjusted_lookup_key = (material_index, str(spec_value))
            update_spec_mapping[unadjusted_lookup_key] = final_sequence

    return sequence_spec_mapping

def update_coordinate_lines(lines, sequence_spec_mapping, space_map):
    """更新坐标行中的序号"""

    in_geometry_section = False  # 标识是否在"300"和" -21"之间的区域内
    for i, line in enumerate(lines):
        line_lstrip = line.lstrip()
        if in_geometry_section and line_lstrip.startswith('-20 '):
            in_geometry_section = False
        elif line_lstrip.startswith('-6 '):
            in_geometry_section = True
        if not in_geometry_section:
            continue

        parts = line_lstrip.split()
        if len(parts) > 8:  # 确保行有足够的列进行检查
            identifier = int(parts[0])
            material_index = int(parts[8].split(',')[0])  # idf文件中的材料序号
            # Skip non-component lines that might be in the geometry section
            if identifier <= 0 or str(material_index) == '0':
                continue
            spec_value = parts[7] #数据行规格
            new_spec_value = space_map.get(i + 1, spec_value)

            key = (int(material_index), str(new_spec_value))
            new_material_index_ = sequence_spec_mapping.get(key)

            # 序号开始位置
            seq_start = line.find(parts[8])
            if new_material_index_ is not None and new_material_index_ != material_index and seq_start != -1:
                material_index = str(new_material_index_)
                # 重建序号部分
                new_seq_part = material_index + ','
                # 替换原始行中的序号部分，保持其他所有内容不变
                lines[i] = line[:seq_start] + new_seq_part + line[seq_start + len(parts[8]):]

def build_material_code_mapping_and_updates(df_sub, sequence_spec_mapping):
    """构建材料代码映射和需要新增的材料代码列表"""
    # 需要新增的材料代码
    need_add_material_code_list = []
    # 在df_sub中新增"修改后的序号"列
    df_sub['修改后的序号'] = df_sub['序号']
    
    # 提取材料代码字典：key为(修改后的序号, 原材料代码)，value为更改后材料代码
    material_code_mapping = {}
    # 兜底：仅按“修改后的序号”映射材料代码（当 Excel 的原材料码格式异常导致无法匹配时使用）
    # key: 修改后的序号(int/str), value: material_code(str)
    material_code_mapping_by_seq = {}

    # 更新df_sub中的序号
    for index, row in df_sub.iterrows():
        original_code = normalize_material_code(row.get("原材料代码"))
        new_code = normalize_material_code(row.get("更改后材料代码"))
        original_seq = row['序号']
        spec = str(row['规格'])
        lookup_key = (original_seq, spec)

        # 如果更改后材料代码为空，使用原材料代码
        material_code = new_code if new_code not in (None, "") else original_code
        if original_code in (None, ""):
            # 极端异常：原材料代码为空，无法建立映射
            continue
        
        # 如果这个序号规格组合在映射表中，使用映射的序号
        final_seq = original_seq
        if lookup_key in sequence_spec_mapping:
            final_seq = sequence_spec_mapping[lookup_key]
        
        df_sub.at[index, '修改后的序号'] = final_seq
        
        # 使用 (修改后的序号, 原材料代码) 作为key
        try:
            final_seq_key = int(final_seq)
        except Exception:
            final_seq_key = final_seq
        material_code_mapping[(final_seq_key, original_code)] = material_code

        # 同序号的兜底映射：只记录第一个“非空”的材料码；若出现冲突，打印提示但不覆盖
        if material_code not in (None, ""):
            if final_seq_key not in material_code_mapping_by_seq:
                material_code_mapping_by_seq[final_seq_key] = material_code
            else:
                if material_code_mapping_by_seq[final_seq_key] != material_code:
                    print(
                        f"WARNING: 序号 {final_seq_key} 在 Excel 中出现不同材料代码："
                        f"{material_code_mapping_by_seq[final_seq_key]} vs {material_code}；"
                        f"将保留第一个用于兜底匹配。"
                    )

        # 材料序号发生变更的材料
        if str(original_seq) != str(final_seq):
            need_add_material_code_list.append({
                "material_code": material_code,
                "old_material_code": original_code,
                "old_material_index": original_seq,
                "new_material_index": final_seq
            })

    return material_code_mapping, material_code_mapping_by_seq, need_add_material_code_list, df_sub

def update_existing_material_codes(lines, material_code_mapping, material_code_mapping_by_seq):
    """更新现有的材料代码"""
    i = 0
    material_definition_index = 0
    total_blocks = 0
    matched_blocks = 0
    updated_blocks = 0
    fallback_matched = 0
    while i < len(lines):
        line_lstrip = lines[i].lstrip()
        # 标识符后面必须有一个空格才能有效（例如"-20"）
        if line_lstrip.startswith(MATERIAL_CODE_PREFIX):
            material_definition_index += 1
            total_blocks += 1
            # 内容在"-20"之后开始（4个字符）
            raw_code = normalize_material_code(line_lstrip[4:].strip())
            material_code_start_line = i  # 记录材料代码开始的行号

            # --- Robustness Check ---
            if not raw_code:
                i += 1
                continue

            # 收集所有连续的"-1"行（材料代码的延续行）
            continuation_lines = []
            temp_i = i + 1
            while temp_i < len(lines) and lines[temp_i].lstrip().startswith(CONTINUATION_PREFIX):
                raw_code += lines[temp_i].lstrip()[3:].strip()
                continuation_lines.append(temp_i)
                temp_i += 1
            # 延续行拼接后再做一次归一化，避免空白/异常字符导致不匹配
            raw_code = normalize_material_code(raw_code)

            # 使用（序号，原材料代码）作为键进行查找
            lookup_key = (material_definition_index, raw_code)
            new_material_code = material_code_mapping.get(lookup_key)
            if lookup_key in material_code_mapping:
                matched_blocks += 1
            else:
                # 兜底：仅按序号匹配（用于 Excel 原材料代码被读成科学计数法/混入空白等情况）
                seq_only_code = material_code_mapping_by_seq.get(material_definition_index)
                if seq_only_code is not None:
                    new_material_code = seq_only_code
                    fallback_matched += 1

            # 如果材料代码需要更新
            if new_material_code and new_material_code != raw_code:
                # 更新-20行的材料代码
                line_prefix = lines[material_code_start_line][:lines[material_code_start_line].find("-20")]
                lines[material_code_start_line] = f"{line_prefix}-20 {new_material_code}\n"

                # 删除所有的延续行（-1行）
                for line_idx in reversed(continuation_lines):
                    lines.pop(line_idx)

                print(f"材料代码(序号: {material_definition_index})已更新: {raw_code} -> {new_material_code}")
                updated_blocks += 1
            
            # 将主循环的索引更新到本材料块之后
            i = temp_i
        else:
            i += 1

    # 每个文件处理完给一个简要汇总，便于快速发现“全部未匹配”的情况
    if total_blocks > 0:
        print(
            "材料代码更新汇总: "
            f"total={total_blocks}, matched_exact={matched_blocks}, matched_fallback={fallback_matched}, "
            f"updated={updated_blocks}, unmatched={total_blocks - matched_blocks - fallback_matched}"
        )

def add_new_material_codes(lines, need_add_material_code_list):
    # 将待新增的材料代码按照材料序号升序排序，防止插入位置错误,会按照这个顺序插入
    need_add_material_code_list.sort(key = lambda x: x['new_material_index'])

    """新增材料代码逻辑"""
    for need_material in need_add_material_code_list:
        old_material_index = need_material["old_material_index"]
        new_material_code = need_material["material_code"]

        # 通过old_material_index找到对应的材料段（第N个材料段）
        current_material_index = 0
        i = 0
        material_block_found = False

        while i < len(lines) and not material_block_found:
            line_lstrip = lines[i].lstrip()

            # 查找-20开头的行
            if line_lstrip.startswith(MATERIAL_CODE_PREFIX):
                current_material_index += 1
                
                # 检查是否是目标序号的材料段
                if current_material_index == old_material_index:
                    # 找到目标材料段，开始复制并修改
                    material_block = []
                    
                    # 复制-20行，但替换材料代码为new_material_code
                    line_prefix = lines[i][:lines[i].find("-20")]
                    new_material_line = f"{line_prefix}-20 {new_material_code}\n"
                    material_block.append(new_material_line)
                    i += 1

                    # 跳过原来的-1延续行（因为新材料代码可能不需要延续行）
                    while i < len(lines) and lines[i].lstrip().startswith(CONTINUATION_PREFIX):
                        i += 1

                    # 复制材料描述等其他行直到下一个材料段或其他段
                    while i < len(lines):
                        current_line = lines[i]
                        current_line_lstrip = current_line.lstrip()

                        # 如果遇到新的材料段(-20)或结束标志，停止复制
                        if (current_line_lstrip.startswith(MATERIAL_CODE_PREFIX) or
                            current_line_lstrip.startswith(END_MARKER)):
                            break

                        # 复制当前行
                        material_block.append(current_line)
                        i += 1

                    # 找到插入位置（999行之前）
                    insert_position = len(lines)
                    for idx, line in enumerate(lines):
                        if line.strip().startswith(END_MARKER):
                            insert_position = idx
                            break

                    # 在999行之前插入复制的材料段
                    for block_line in reversed(material_block):
                        lines.insert(insert_position, block_line)

                    material_block_found = True
                    print(f"已根据第{old_material_index}个材料段创建新材料段，材料代码：{new_material_code}")
                    break
                else:
                    # 跳过当前材料段的所有行
                    i += 1
                    # 跳过-1延续行
                    while i < len(lines) and lines[i].lstrip().startswith(CONTINUATION_PREFIX):
                        i += 1
                    # 跳过材料描述等其他行
                    while i < len(lines):
                        current_line = lines[i]
                        current_line_lstrip = current_line.lstrip()
                        if (current_line_lstrip.startswith(MATERIAL_CODE_PREFIX) or
                            current_line_lstrip.startswith(END_MARKER)):
                            break
                        i += 1
            else:
                i += 1

        if not material_block_found:
            print(f"未找到第{old_material_index}个材料段")

def adjust_material_description(description):
    """处理材料描述中的特殊情况和关键词"""
    description = description.replace('REDUCERASTM', 'REDUCER ASTM')
    description = description.replace('ONEEND', 'ONE END')
    description = description.replace('SWAGED', 'SW AGED')
    description = description.replace('ASTMA', 'ASTM A')
    description = description.replace('SW AGED', 'SWAGED')
    description = description.replace('DA SW', 'DASW')
    description = description.replace('5STD', '5 STD')
    description = description.replace('A234G', 'A234 G')
    description = description.replace('A403G', 'A403 G')
    description = description.replace('X SCH', 'XSCH')
    description = description.replace('SCH X', 'SCHX')
    description = description.replace('321SW', '321 SW')
    description = description.replace('304SW', '304 SW')
    description = description.replace('9STD', '9 STD')
    description = description.replace('TUDEDOUBLE', 'TUDE DOUBLE')
    description = description.replace('NECKFLANGE', 'NECK FLANGE')
    description = description.replace('A105SW', 'A105 SW')
    description = description.replace('A403WP', 'A403 WP')
    description = description.replace('GALVANIZEDNPT', 'GALVANIZED NPT')
    description = description.replace('A182F', 'A182 F')
    description = description.replace('B36. 19', 'B36.19')
    description = description.replace(' / ', '/')
    description = description.replace('FLANGESTL', 'FLANGE STL')
    return description

def read_file_lines_with_fallback_encodings(file_path, encodings=('utf-8', 'gbk')):
    """
    使用多种编码尝试读取文件内容
    :param file_path: 文件路径
    :param encodings: 编码格式元组
    :return: 文件内容行列表
    """
    for encoding in encodings:
        try:
            with open(file_path, 'r', encoding=encoding) as file:
                return file.readlines()
        except UnicodeDecodeError:
            continue
    raise ValueError(f"Failed to decode file: {file_path} with provided encodings: {encodings}")

# 检测文件的编码
def detect_file_encoding(file_path):
    """检测文件编码"""
    with open(file_path, 'rb') as f:
        result = chardet.detect(f.read())
    return result['encoding']

# 获取规格map
def get_space_map_by_components(all_components):
    # Build graph ONLY from geometric components for analysis and visualization
    graph = process_idf_to_excel.create_topology_graph(all_components)

    # Centrally calculate all final specifications
    return process_idf_to_excel.calculate_final_specs(all_components, graph)

# 定义一个处理IDF文件的函数
def process_idf_file(idf_path, df_sub):
    try:
        # 检测 IDF 文件的编码
        original_encoding = detect_file_encoding(idf_path)

        # 尝试读取文件，使用检测到的编码
        with open(idf_path, 'r', encoding=original_encoding, errors='ignore') as file:
            lines = file.readlines()
    except Exception as e:
        print(f"读取文件失败 {idf_path}: {e}")
        return None, df_sub

    try:
        # 获取"序号"重复的行数据
        duplicate_sequence_rows = get_duplicate_sequence_data(df_sub)

        # 当前坐标数据对象集合
        coordinate_data_line_list = process_idf_to_excel.parse_components(lines)
        # 规格map
        space_map = get_space_map_by_components(coordinate_data_line_list)

        # 获取df_sub中序号的最大值
        max_sequence = df_sub['序号'].max()

        # 创建序号规格映射
        sequence_spec_mapping = create_spec_mapping(
            coordinate_data_line_list, duplicate_sequence_rows, space_map, max_sequence
        )

        # 更新坐标行中的序号
        update_coordinate_lines(lines, sequence_spec_mapping, space_map)

        # 构建材料代码映射和需要新增的材料代码列表
        material_code_mapping, material_code_mapping_by_seq, need_add_material_code_list, df_sub = build_material_code_mapping_and_updates(df_sub, sequence_spec_mapping)

        # 更新现有的材料代码
        update_existing_material_codes(lines, material_code_mapping, material_code_mapping_by_seq)

        # 新增材料代码逻辑
        add_new_material_codes(lines, need_add_material_code_list)



        # 返回修改后的文件内容、编码和df_sub，不在这里写入文件
        return {
            'lines': lines,
            'encoding': original_encoding,
            'path': idf_path
        }, df_sub
        
    except Exception as e:
        print(f"处理文件失败 {idf_path}: {e}")
        return None, df_sub

def write_idf_file(idf_data):
    """写入IDF文件"""
    try:
        # 首先尝试使用原始编码
        with open(idf_data['path'], 'w', encoding=idf_data['encoding']) as file:
            file.writelines(idf_data['lines'])
        return True
    except UnicodeEncodeError as e:
        print(f"编码错误 {idf_data['path']}: {e}")
        # 尝试使用UTF-8编码
        try:
            print(f"尝试使用UTF-8编码写入: {idf_data['path']}")
            with open(idf_data['path'], 'w', encoding='utf-8') as file:
                file.writelines(idf_data['lines'])
            return True
        except Exception as e2:
            print(f"UTF-8编码也失败 {idf_data['path']}: {e2}")
            # 最后尝试使用UTF-8编码并忽略错误
            try:
                print(f"尝试使用UTF-8编码忽略错误写入: {idf_data['path']}")
                with open(idf_data['path'], 'w', encoding='utf-8', errors='ignore') as file:
                    file.writelines(idf_data['lines'])
                return True
            except Exception as e3:
                print(f"所有编码尝试都失败 {idf_data['path']}: {e3}")
                return False
    except Exception as e:
        print(f"写入IDF文件失败 {idf_data['path']}: {e}")
        return False

def resolve_idf_path(search_root, unit_name, idf_filename):
    """
    按 process_idf_to_excel-260417.py 的扫描方式反向定位 IDF：
    材料表中的“单元名称”来自 IDF 所在目录 basename，“文件名”来自 IDF 文件名。
    """
    root = Path(search_root).resolve()
    filename = str(idf_filename).strip()
    unit = "" if unit_name is None or pd.isna(unit_name) else str(unit_name).strip()

    direct_candidates = []
    if unit:
        direct_candidates.append(root / unit / filename)
    direct_candidates.append(root / filename)

    for candidate in direct_candidates:
        if candidate.exists():
            return str(candidate)

    matches = []
    for candidate in root.rglob(filename):
        if not candidate.is_file():
            continue
        if unit and candidate.parent.name != unit:
            continue
        matches.append(candidate)

    if not matches:
        return None

    matches = sorted(matches, key=lambda item: str(item))
    if len(matches) > 1:
        print(
            f"WARNING: 找到多个匹配 IDF，使用第一个: 单元={unit or '<空>'}, 文件={filename}, "
            f"匹配数={len(matches)}, 选中={matches[0]}"
        )
    return str(matches[0])

if __name__ == '__main__':
    # 读取Excel文件
    excel_path = os.path.abspath('./IDF拓扑材料表.xlsx')
    idf_search_root = os.path.dirname(excel_path) or os.getcwd()
    
    # 备份Excel文件
    backup_path = backup_excel_file(excel_path)
    
    df = pd.read_excel(excel_path, sheet_name='Materials', engine='openpyxl')

    # 存储所有修改后的数据和IDF文件数据
    updated_dataframes = []
    idf_files_to_write = []  # 存储需要写入的IDF文件数据

    # 按“单元名称 + 文件名”分组处理，避免不同单元存在同名 IDF 时只写回其中一个
    # 注意：这里的“文件名”通常就是具体 IDF 文件名（含扩展名），并非管线号。
    for (unit_name, idf_filename), group in df.groupby(['单元名称', '文件名'], dropna=False):
        idf_path = resolve_idf_path(idf_search_root, unit_name, idf_filename)

        if idf_path and os.path.exists(idf_path):
            # 处理IDF文件并获取修改后的数据
            idf_data, updated_group = process_idf_file(idf_path, group)
            if idf_data:
                updated_dataframes.append(updated_group)
                idf_files_to_write.append(idf_data)
                print(f"文件 {idf_path} 处理完成，等待事务提交。")
            else:
                print(f"文件 {idf_path} 处理失败，保留原数据。")
                # 即使处理失败，也要保留原数据，但添加"修改后的序号"列
                group['修改后的序号'] = group['序号']
                updated_dataframes.append(group)
        else:
            print(f"文件不存在: 单元={unit_name}, 文件={idf_filename}, 搜索根目录={idf_search_root}")
            # 即使文件不存在，也要保留原数据，但添加"修改后的序号"列
            group['修改后的序号'] = group['序号']
            updated_dataframes.append(group)
    
    # 合并所有修改后的数据
    if updated_dataframes:
        updated_df = pd.concat(updated_dataframes, ignore_index=True)
        
        # 首先检查Excel文件是否可以写入
        print(f"\n正在验证Excel文件写入权限: {excel_path}")
        try:
            # 检查Excel文件权限（不实际写入内容）
            if os.path.exists(excel_path):
                if not os.access(excel_path, os.W_OK):
                    raise PermissionError(f"Excel文件没有写入权限，可能被其他程序占用: {excel_path}")
            else:
                directory = os.path.dirname(excel_path)
                if not os.access(directory, os.W_OK):
                    raise PermissionError(f"Excel文件目录没有写入权限: {directory}")
            
            # 尝试创建一个临时测试文件来验证写入权限
            test_excel_path = excel_path + ".test_write"
            try:
                with open(test_excel_path, 'w') as test_file:
                    test_file.write("test")
                os.remove(test_excel_path)
                print(f"✓ Excel文件验证通过: {excel_path}")
            except Exception as e:
                raise PermissionError(f"无法写入Excel文件位置: {e}")
                
        except Exception as e:
            print(f"✗ Excel文件验证失败: {e}")
            print("\n事务中止: Excel文件无法写入，所有文件都不会被修改。")
            print("请关闭可能占用Excel文件的程序（如Excel、WPS等）后重试。")
            exit(1)
    
    # 如果有IDF文件需要写入，先验证所有文件都能成功写入
    if idf_files_to_write:
        print(f"\n正在验证 {len(idf_files_to_write)} 个IDF文件的写入权限...")
        
        # 预检查：验证所有IDF文件都能写入（不实际写入内容）
        validation_failed = False
        failed_files = []
        
        for idf_data in idf_files_to_write:
            try:
                file_path = idf_data['path']
                
                # 检查文件是否存在以及是否有写入权限
                if os.path.exists(file_path):
                    # 文件存在，检查是否可写
                    if not os.access(file_path, os.W_OK):
                        raise PermissionError(f"文件没有写入权限: {file_path}")
                else:
                    # 文件不存在，检查目录是否可写
                    directory = os.path.dirname(file_path)
                    if not os.path.exists(directory):
                        raise FileNotFoundError(f"目录不存在: {directory}")
                    if not os.access(directory, os.W_OK):
                        raise PermissionError(f"目录没有写入权限: {directory}")
                
                # 测试编码是否会出现问题（不实际写入文件）
                test_content = ''.join(idf_data['lines'][:10])  # 测试前10行
                test_content.encode(idf_data['encoding'])
                
                print(f"✓ 验证通过: {file_path}")
            except Exception as e:
                print(f"✗ 验证失败: {file_path} - {e}")
                validation_failed = True
                failed_files.append((file_path, str(e)))
        
        if validation_failed:
            print(f"\n❌ 预检查失败，发现 {len(failed_files)} 个文件无法写入:")
            for failed_file, error in failed_files:
                print(f"  - {failed_file}: {error}")
            print("\n事务中止: 为保证数据一致性，Excel文件和所有IDF文件都不会被修改。")
            print("请解决上述文件的写入问题后重试。")
            exit(1)
        
        try:
            # 预检查通过后，先尝试写入Excel文件
            with pd.ExcelWriter(excel_path, engine='openpyxl', mode='w') as writer:
                updated_df.to_excel(writer, sheet_name='Materials', index=False)
            
            print(f"\n✅ Excel文件更新成功: {excel_path}")
            
            # Excel写入成功后，批量写入所有IDF文件
            successful_writes = 0
            failed_writes = 0
            failed_files = []
            
            for idf_data in idf_files_to_write:
                if write_idf_file(idf_data):
                    successful_writes += 1
                    print(f"✓ IDF文件写入成功: {idf_data['path']}")
                else:
                    failed_writes += 1
                    failed_files.append(idf_data['path'])
                    print(f"✗ IDF文件写入失败: {idf_data['path']}")
            
            if failed_writes > 0:
                print(f"\n❌ 事务失败: 有 {failed_writes} 个IDF文件写入失败")
                print("失败的文件列表:")
                for failed_file in failed_files:
                    print(f"  - {failed_file}")
                
                print("\n正在回滚Excel文件...")
                # 回滚Excel文件
                if restore_excel_file(excel_path, backup_path):
                    print("✅ Excel文件已回滚到原始状态")
                else:
                    print("❌ Excel文件回滚失败，请手动恢复备份文件")
                    if backup_path:
                        print(f"备份文件位置: {backup_path}")
                
                print("所有更改已回滚，请解决IDF文件写入问题后重试。")
            else:
                print(f"\n✅ 事务完全成功:")
                print(f"- Excel文件已更新: {excel_path}")
                print(f"- IDF文件全部写入成功: {successful_writes} 个")
                print(f"- 总共处理了 {len(updated_df)} 行数据")
                
                # 统计序号变更情况
                changed_count = len(updated_df[updated_df['序号'] != updated_df['修改后的序号']])
                print(f"- 其中 {changed_count} 行数据的序号发生了变更")
                
                # 清理备份文件（可选）
                try:
                    if backup_path and os.path.exists(backup_path):
                        os.remove(backup_path)
                        print(f"✓ 已清理备份文件: {backup_path}")
                except:
                    print(f"备份文件保留: {backup_path}")
            
        except Exception as e:
            print(f"\n❌ Excel文件写入失败: {e}")
            print("事务回滚: 所有IDF文件都不会被修改。")
            print("请检查Excel文件是否被其他程序占用。")
            
    else:
        print("没有数据需要处理")
