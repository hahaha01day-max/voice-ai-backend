from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import json
import asyncio
import difflib
import httpx

app = FastAPI()

SPLATFORM_API = "https://proapi.sspa.com.vn"


# ─────────────────────────────────────────────
# Lấy danh sách sản phẩm thật từ SPLATFORM API
# ─────────────────────────────────────────────
async def fetch_products_from_api(shop_id: str, chain_id: str, token: str) -> list:
    url = f"https://test-apigateway.sfin.vn/products/{shop_id}/spa-products/0/v1.2"
    headers = {
        "Content-Type": "application/json",
        "appId": "SSHOP",
        "chainId": str(chain_id),
        "shopId": str(shop_id),
        "appVersion": "1.453",
        "Authorization": token
    }
    
    all_products = []
    page = 0
    size = 100
    
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            while True:
                params = {
                    "page": page, 
                    "size": size, 
                    "shop_id": str(shop_id), 
                    "requireStock": "null", 
                    "sort": "createdDateMilisecond,DESC", 
                    "type": 0, 
                    "isTopping": "false", 
                    "categoryId": ""
                }
                res = await client.get(url, headers=headers, params=params)
                if res.status_code == 200:
                    data = res.json()
                    # Chuẩn hoá về format dùng nội bộ
                    res_data = data.get("data", [])
                    if isinstance(res_data, dict):
                        raw_list = res_data.get("content", [])
                    else:
                        raw_list = res_data
                        
                    if not raw_list:
                        break
                        
                    for p in raw_list:
                        # Normalize key names but preserve the full object!
                        p["productId"] = p.get("productId") or p.get("id")
                        if not p.get("productName"):
                            p["productName"] = p.get("productName") or p.get("name", "")
                        if p.get("price") is None:
                            p["price"] = p.get("salePrice", 0)
                        
                        all_products.append(p)
                        
                    # Lấy metadata phân trang của cục API Splatform
                    page_info = data.get("page", {})
                    has_next = page_info.get("has_next", False)
                    
                    if not has_next:
                        break
                    
                    page += 1
                else:
                    print(f"[API] Lỗi {res.status_code} khi lấy sản phẩm: {res.text[:200]}")
                    break
                    
            print(f"[API] Tải được tổng {len(all_products)} sản phẩm cho shop {shop_id} qua {page+1} trang.")
            return all_products
    except Exception as e:
        print(f"[API] Exception: {e}")
    
    return []


# ─────────────────────────────────────────────
# Fallback hardcode nếu API không khả dụng
# ─────────────────────────────────────────────
FALLBACK_PRODUCTS_DB = [
    {"productId": "PRD_001", "productName": "Trà sữa trân châu", "price": 35000},
    {"productId": "PRD_002", "productName": "Sinh tố lúa mạch",  "price": 40000},
    {"productId": "PRD_003", "productName": "Cafe đen đá",        "price": 25000},
    {"productId": "PRD_004", "productName": "Bánh mì chả lụa",   "price": 20000},
]


# ─────────────────────────────────────────────
# Hybrid Search: tìm sản phẩm gần đúng nhất
# ─────────────────────────────────────────────
def map_product_engine(query_name: str, products_db: list):
    names = [p["productName"] for p in products_db]
    matches = difflib.get_close_matches(query_name, names, n=1, cutoff=0.3)
    if matches:
        return next((p for p in products_db if p["productName"] == matches[0]), None)
    return None


# ─────────────────────────────────────────────
# NLU Engine: Transcript → JSON items
# ─────────────────────────────────────────────
def extract_quantity(transcript: str):
    words = transcript.lower().split()
    mapping = {"một":1, "hai":2, "ba":3, "bốn":4, "năm":5, "sáu":6, "bảy":7, "tám":8, "chín":9, "mười":10}
    for w in words:
        if w.isdigit():
            return int(w)
        if w in mapping:
            return mapping[w]
    return 1

import re

def parse_vietnamese_number(text: str) -> str:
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

def normalize_quantity_words(text: str) -> str:
    text = text.lower()
    words = r'\b(một|mốt|hai|ba|bốn|tư|năm|lăm|nhăm|sáu|bảy|bẩy|tám|chín|mười|mươi|chục|trăm|nghìn|ngàn|triệu|tỷ|tỉ|lẻ|linh|không)\b'
    pattern = r'(?:' + words + r'(?:\s+)?)+'
    
    def replacer(match):
        matched_str = match.group(0).strip()
        num_str = parse_vietnamese_number(matched_str)
        return num_str + " " if num_str != "0" else matched_str
        
    return re.sub(pattern, replacer, text)

def nlu_engine_extract_json(transcript: str, products_db: list):
    items = []
    if not products_db:
        return {"items": []}

    transcript = normalize_quantity_words(transcript)

    # Split by common Vietnamese delimiters AND positive lookahead for quantities
    # Như vậy "Một sữa milo hai kẹo dẻo" -> ["Một sữa milo", "hai kẹo dẻo"]
    parts = re.split(r',|\b(?:và|với|cùng)\b|(?=\b(?:\d+|một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười|chục|lố)\b)', transcript)
    
    for part in parts:
        if not part or part.strip() in ['và', 'với', 'cùng', '']:
            continue
            
        part_text = part.strip()
        t_words = set(part_text.split())
        if not t_words:
            continue

        best_product = None
        best_score = 0
        
        for p in products_db:
            name = p.get("productName", "").lower()
            if not name: continue
            
            n_words = set(name.split())
            overlap = len(t_words.intersection(n_words))
            
            if overlap > 0:
                if overlap > best_score:
                    best_score = overlap
                    best_product = p
                elif overlap == best_score:
                    # Tie-breaker: shorter name is likely a more exact match
                    if best_product and len(name) < len(best_product.get("productName", "")):
                        best_product = p

        # Ngưỡng (Threshold): Cần trùng ít nhất 1 từ
        if best_product and best_score >= 1:
            qty = extract_quantity(part_text)
            
            # --- Variant detection ---
            best_variant = None
            best_var_score = 0
            variants = best_product.get("variants", [])
            for var in variants:
                v_name = (var.get("name") or var.get("variantName") or "").lower()
                if not v_name or v_name == "mặc định":
                    continue
                # Split variant name by spaces or colons (e.g. "size: l" -> ["size", "l"])
                v_words = set(re.split(r'\s|:', v_name))
                v_words = {w for w in v_words if w}
                
                overlap = len(t_words.intersection(v_words))
                if overlap > best_var_score:
                    best_var_score = overlap
                    best_variant = var

            var_id = best_variant.get("variantId") if best_variant else None
            var_name = best_variant.get("name") if best_variant else None
            var_price = best_variant.get("price") if best_variant else best_product.get("price", 0)

            # Check if this product/variant is already in items to aggregate
            existing_idx = next((i for i, item in enumerate(items) if item["productId"] == best_product["productId"] and item.get("variantId") == var_id), -1)
            
            if existing_idx > -1:
                items[existing_idx]["quantity"] += qty
            else:
                items.append({
                    "productId": best_product["productId"],
                    "variantId": var_id,
                    "variantName": var_name,
                    "name": best_product["productName"] + (f" ({var_name})" if var_name else ""),
                    "price": var_price,
                    "quantity": qty,
                    "full_product": best_product
                })
        
    return {"items": items}


# ─────────────────────────────────────────────
# WebSocket Endpoint
# ─────────────────────────────────────────────
@app.websocket("/api/ai/stream")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    print("[WS] New connection established.")

    audio_chunk_count = 0
    products_db       = []  # Sẽ được nạp sau khi nhận auth

    try:
        while True:
            data    = await websocket.receive_text()
            message = json.loads(data)
            mtype   = message.get("type")

            # ── Bước 1: App gửi auth → tải sản phẩm thật từ API ─────────
            if mtype == "auth":
                shop_id  = message.get("shopId", "")
                chain_id = message.get("chainId", "")
                token    = message.get("token",  "")
                print(f"[WS] Nhận auth — shopId={shop_id}, chainId={chain_id}")

                if shop_id and token:
                    products_db = await fetch_products_from_api(shop_id, chain_id, token)

                # Nếu API lỗi hoặc không có auth → dùng fallback
                if not products_db:
                    print("[WS] Dùng FALLBACK_PRODUCTS_DB")
                    products_db = FALLBACK_PRODUCTS_DB

                await websocket.send_json({
                    "type":          "ready",
                    "productCount":  len(products_db),
                    "source":        "api" if (shop_id and token and len(products_db) > 4) else "fallback"
                })

            # ── Bước 2: Nhận audio chunks ─────────────────────────────────
            elif mtype == "audio":
                audio_chunk_count += 1

            # ── Bước 3: Nhận text trực tiếp ──────────────────────────────
            elif mtype == "text":
                transcript = message.get("text", "")
                print(f"[WS] Nhận text trực tiếp: {transcript}")
                await websocket.send_json({"type": "transcript", "text": transcript})
                
                if not products_db:
                    products_db = FALLBACK_PRODUCTS_DB
                
                nlp_result = nlu_engine_extract_json(transcript, products_db)
                print(f"[WS] NLP result: {json.dumps(nlp_result, ensure_ascii=False)}")
                await websocket.send_json({"type": "nlp_result", "data": nlp_result})

            # ── Bước 4: EOF → phân tích → trả kết quả ────────────────────
            elif mtype == "eof":
                print(f"[WS] EOF — {audio_chunk_count} chunks nhận được")

                # Nếu chưa load products (App không gửi auth), dùng fallback
                if not products_db:
                    products_db = FALLBACK_PRODUCTS_DB

                # Mock dynamic transcript dựa theo độ dài ghi âm
                if audio_chunk_count < 10:
                    fake_transcript = "Cho mình 1 bánh mì chả lụa"
                elif audio_chunk_count < 30:
                    fake_transcript = "Cho mình 1 ly trà sữa và 1 ly matcha"
                else:
                    fake_transcript = "Cho mình 2 ly sinh tố lúa mạch size L ít đá"

                await websocket.send_json({"type": "transcript", "text": fake_transcript})

                await asyncio.sleep(0.8)  # Giả lập inference delay

                nlp_result = nlu_engine_extract_json(fake_transcript, products_db)
                print(f"[WS] NLP result: {json.dumps(nlp_result, ensure_ascii=False)}")

                await websocket.send_json({"type": "nlp_result", "data": nlp_result})

                # Reset counter cho lần nói tiếp theo
                audio_chunk_count = 0

    except WebSocketDisconnect:
        print("[WS] Kết nối đã đóng.")
    except Exception as e:
        print(f"[WS] Lỗi: {e}")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
