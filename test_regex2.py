import re

def normalize_quantity_words(text: str):
    text = text.lower()
    mapping = {
        "mười một": "11", "mười hai": "12", "mười ba": "13", "mười bốn": "14", 
        "mười lăm": "15", "mười năm": "15", "mười sáu": "16", "mười bảy": "17", 
        "mười tám": "18", "mười chín": "19", "hai mươi": "20", "ba mươi": "30",
        "năm mươi": "50"
    }
    for k, v in mapping.items():
        text = text.replace(k, v)
    return text

transcript = "Mười chín mainboard và hai mươi máy tính một sữa milo 11 kẹo"
transcript = normalize_quantity_words(transcript)
parts = re.split(r',|\b(?:và|với|cùng)\b|(?=\b(?:\d+|một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười)\b)', transcript)

print("PARTS:")
for p in parts:
    print(repr(p))

