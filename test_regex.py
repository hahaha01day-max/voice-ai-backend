import re

transcript = "Một sữa milo một kẹo dẻo và 2 chả lụa"
parts = re.split(r',|\b(?:và|với|cùng)\b|(?=\b(?:1|2|3|4|5|6|7|8|9|10|một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười)\b)', transcript.lower())
print(parts)

