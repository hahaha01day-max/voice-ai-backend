import re

def parse_vietnamese_number(text):
    val_map = {
        'một': 1, 'mốt': 1, 'hai': 2, 'ba': 3, 'bốn': 4, 'tư': 4,
        'năm': 5, 'lăm': 5, 'nhăm': 5, 'sáu': 6, 'bảy': 7, 'bẩy': 7, 'tám': 8, 'chín': 9,
        'mười': 10, 'chục': 10, 'mươi': 10,
        'trăm': 100,
        'nghìn': 1000, 'ngàn': 1000,
        'triệu': 1000000,
        'tỷ': 1000000000, 'tỉ': 1000000000,
        'lẻ': 0, 'linh': 0, 'không': 0
    }
    
    tokens = text.strip().split()
    if not tokens: return ""
    
    total = 0
    current_val = 0
    has_digit = False
    
    for token in tokens:
        if token not in val_map:
            continue
            
        v = val_map[token]
        has_digit = True
        
        if v == 10:
            if current_val == 0:
                current_val = 10
            else:
                current_val = current_val * 10
        elif v == 100:
            if current_val == 0: current_val = 1
            if token == 'trăm' and 'không' in tokens[:tokens.index(token)+1][-2:]:
                current_val = 0 # không trăm
            total += current_val * 100
            current_val = 0
        elif v == 1000 or v == 1000000 or v == 1000000000:
            if current_val == 0: current_val = 1
            total += current_val
            total *= v
            current_val = 0
        elif v == 0:
            pass # just structural
        else:
            current_val += v
            
    if has_digit:
        total += current_val
        return str(total)
    return text

def replace_vietnamese_numbers(text):
    text = text.lower()
    words = r'\b(một|mốt|hai|ba|bốn|tư|năm|lăm|nhăm|sáu|bảy|bẩy|tám|chín|mười|mươi|chục|trăm|nghìn|ngàn|triệu|tỷ|tỉ|lẻ|linh|không)\b'
    pattern = r'(?:' + words + r'(?:\s+)?)+'
    
    def replacer(match):
        matched_str = match.group(0).strip()
        num_str = parse_vietnamese_number(matched_str)
        return num_str + " " if num_str != "0" else matched_str
        
    return re.sub(pattern, replacer, text)

print(replace_vietnamese_numbers("một trăm mainboard"))
print(replace_vietnamese_numbers("Cho một trăm năm mươi năm sữa milo và hai mươi kẹo dẻo"))
print(replace_vietnamese_numbers("một nghìn không trăm mười hai cái"))
