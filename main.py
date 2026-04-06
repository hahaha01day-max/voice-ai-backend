from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import json
import asyncio
import difflib
import httpx
import base64
import io
import wave
import os
import tempfile
from faster_whisper import WhisperModel
from groq import Groq

# API key Groq (lưu ở .env hoặc hardcode local)
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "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")
groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None
print(f"[Groq] {'Client sẵn sàng ✅' if groq_client else '❌ Không có API key'}")

app = FastAPI()

# ─────────────────────────────────────────────
# Khởi tạo Whisper Model
# - tiny  : ~75MB   — nhanh nhưng sai nhiều với tiếng Việt
# - small : ~244MB  — cân bằng tốt giữa tốc độ & độ chính xác (KHUYÊN DÙNG)
# - medium: ~769MB  — chính xác nhất nhưng chậm hơn
# Lần đầu chạy sẽ tự download về ~/.cache/huggingface
# ─────────────────────────────────────────────
print("[Whisper] Kiểm tra model medium...")
from huggingface_hub import snapshot_download
from tqdm import tqdm
import os

model_name = "Systran/faster-whisper-medium"
cache_dir   = os.path.expanduser("~/.cache/huggingface/hub")

print("[Whisper] Đang kiểm tra & tải model medium (~769MB lần đầu)...")
snapshot_download(
    repo_id=model_name,
    cache_dir=cache_dir,
    local_files_only=False,
    # tqdm tự hiện progress bar — các file đã tải sẽ hiện 100% ngay
)
print("[Whisper] Download hoàn tất!")

whisper_model = WhisperModel("medium", device="cpu", compute_type="int8")
print("[Whisper] Model medium sẵn sàng! ✅")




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
# Chuẩn hoá giọng vùng miền (Miền Bắc)
# tr → ch, s ↔ x, r → d/gi, l → n (một số từ)
# ─────────────────────────────────────────────
def normalize_dialect(text: str) -> str:
    import re
    t = text.lower().strip()

    # Bảng thay thế âm đầu phổ biến giọng Bắc
    # (chỉ thay ở đầu âm tiết để tránh match giữa chữ)
    replacements = [
        # tr → ch: "trà" → "chà", "trứng" → "chứng"
        (r'\btr', 'ch'),
        # x → s: "xữa" → "sữa", "xe" → "se" (cẩn thận)
        (r'\bx([uưôơaăeêiyo])', r's\1'),
        # s → x khi cần (Whisper đôi khi ngược)
        # r → d/gi: "rau" → "dau"
        (r'\br([aăâeêiôơuưy])', r'd\1'),
        # gi → d: "giá" → "dá" và ngược lại ít dùng nên bỏ qua
        # d → gi khi Whisper đọc sai
        # ch → tr (ngược lại nếu người nam nói)
    ]

    # Áp dụng từng rule
    for pattern, replacement in replacements:
        t = re.sub(pattern, replacement, t)

    print(f"[Dialect] Sau normalize: '{t}'")
    return t


# ─────────────────────────────────────────────
# LLM Correction Layer (Groq)
# Kiểm tra và sửa transcript trước khi vào NLU
# ─────────────────────────────────────────────
async def llm_correct_transcript(raw_text: str, product_names: list) -> str:
    if not groq_client or not raw_text:
        return raw_text
    try:
        product_list_str = ", ".join(product_names[:40])
        prompt = f"""Bạn là AI phiên dịch đơn đặt hàng tại quán ăn/cà phê.

Danh sách sản phẩm có sẵn: [{product_list_str}]

Khách nói (AI nghe, có thể sai tên/phát âm): "{raw_text}"

BẢNG PHIÊN ÂM THƯỜNG BỊ SAI:
- "sa / xa / xi / sai / xai" + "mờ/em/lờ/en/ét" → "size m/l/s"
- "sa mờ" / "xi mờ" / "sai mờ" → "size m"
- "sa lờ" / "xi lờ" / "sai lờ" → "size l"  
- "sa ét" / "xi ét" → "size s"
- "it đá" / "ít đờ" → "ít đá"

LUẬT BẮT BUỘC:
1. GIỮ NGUYÊN TẤT CẢ SẢN PHẨM - KHÔNG được xóa bất kỳ item nào dù nghe lạ
2. GIỮ NGUYÊN số lượng (1, 2, một, hai...) và size (m, l, s)
3. Chỉ sửa FROM → tên sản phẩm khớp danh sách, KHÔNG thêm/bớt item
4. Trả về 1 câu duy nhất, không giải thích

Ví dụ đúng:
- "cho 1 trà sữa sa mờ và 1 trà sữa sa lờ" → "cho 1 trà sữa size m và 1 trà sữa size l"
- "2 sinh tố lúa mạc ít đá" → "2 sinh tố lúa mạch ít đá"
- "một ca phê den và hai trà sữa sa mờ" → "một cà phê đen và hai trà sữa size m" """

        loop = asyncio.get_event_loop()
        resp = await loop.run_in_executor(
            None,
            lambda: groq_client.chat.completions.create(
                model="llama-3.1-8b-instant",
                messages=[
                    {"role": "system", "content": "Bạn là AI sửa đơn hàng. Chỉ trả về câu đã sửa, không giải thích, không xóa sản phẩm nào."},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=200,
                temperature=0.0,
            )
        )
        corrected = resp.choices[0].message.content.strip()
        corrected = corrected.strip('"').strip("'")
        print(f"[Groq] 🤖 '{raw_text}' → '{corrected}'")

        # ── Validation: loại bỏ kết quả Groq "lạc đề" ──────────────────
        corrected_lower = corrected.lower()
        # Nếu Groq trả lời như AI assistant thay vì sửa text → dùng nguyên bản
        BAD_PATTERNS = ["xin lỗi", "không hiểu", "bạn có thể", "tôi không", "vui lòng", "hãy đăng ký"]
        is_off_script = any(p in corrected_lower for p in BAD_PATTERNS)
        is_too_long   = len(corrected) > len(raw_text) * 2.5
        if is_off_script or is_too_long:
            print(f"[Groq] ⚠️  Kết quả lạc đề (off_script={is_off_script}, too_long={is_too_long}) → giữ nguyên")
            return raw_text
        # ────────────────────────────────────────────────────────────────
        return corrected
    except Exception as e:
        print(f"[Groq] ❌ Lỗi, giữ nguyên: {e}")
        return raw_text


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
        
        # Loại số khỏi t_words để tránh số lượng ("1","2"...) khớp nhầm tên sp có số
        t_words_content = {w for w in t_words if not w.isdigit()}
        if not t_words_content:
            continue

        for p in products_db:
            name = p.get("productName", "").lower()
            if not name: continue
            
            # Loại số khỏi tên sản phẩm ("kẹo dẻo 1" → {"kẹo", "dẻo"})
            n_words = {w for w in set(name.split()) if not w.isdigit()}
            if not n_words: continue

            overlap = len(t_words_content.intersection(n_words))
            
            if overlap > 0:
                if overlap > best_score:
                    best_score = overlap
                    best_product = p
                elif overlap == best_score:
                    if best_product and len(name) < len(best_product.get("productName", "")):
                        best_product = p

        # Ngưỡng động theo độ dài tên sản phẩm:
        # - Tên ngắn (≤ 2 từ)  → cần ≥ 1 từ trùng
        # - Tên trung bình (3-4 từ) → cần ≥ 2 từ trùng
        # - Tên dài (≥ 5 từ)   → cần ≥ 3 từ trùng
        if best_product and best_score >= 1:
            pname_words = {w for w in best_product.get("productName", "").lower().split() if not w.isdigit()}
            name_len = len(pname_words)
            required = 1 if name_len <= 2 else (2 if name_len <= 4 else 3)
            if best_score < required:
                continue  # Không đủ từ trùng → bỏ qua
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
    audio_buffer     = []  # Lưu raw audio base64 chunks
    products_db      = []  # Sẽ được nạp sau khi nhận auth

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
                raw_data = message.get("data", "")
                if raw_data:
                    audio_buffer.append(raw_data)  # Gom chunk base64 lại

            # ── Bước 3: Nhận text trực tiếp ──────────────────────────────
            elif mtype == "text":
                transcript = message.get("text", "")
                print(f"[WS] Nhận text trực tiếp: {transcript}")
                transcript = normalize_dialect(transcript)
                product_names = [p.get("productName", "") for p in products_db]
                transcript = await llm_correct_transcript(transcript, product_names)
                await websocket.send_json({"type": "transcript", "text": transcript})
                
                if not products_db:
                    products_db = FALLBACK_PRODUCTS_DB
                
                nlp_result = nlu_engine_extract_json(transcript, products_db)
                print(f"[WS] NLP result: {json.dumps(nlp_result, ensure_ascii=False)}")
                await websocket.send_json({"type": "nlp_result", "data": nlp_result})

            # ── Bước 4: EOF → phân tích → trả kết quả ────────────────────
            elif mtype == "eof":
                print(f"[WS] EOF — {audio_chunk_count} chunks nhận được")

                # Nếu chưa load products, dùng fallback
                if not products_db:
                    products_db = FALLBACK_PRODUCTS_DB

                # Ghép các raw PCM chunk thành file WAV và dùng Whisper thật
                transcript = ""
                if audio_buffer:
                    try:
                        # Giải mã base64 → raw PCM bytes
                        raw_pcm = b"".join(base64.b64decode(chunk) for chunk in audio_buffer)
                        duration_s = len(raw_pcm) / (16000 * 2)  # 16kHz, 16-bit
                        print(f"[Whisper] Tổng PCM: {len(raw_pcm)} bytes ({duration_s:.1f}s) — đang transcribe...")

                        # Bỏ qua nếu audio quá ngắn (< 1s) → Whisper hay hallucination
                        if len(raw_pcm) < 32000:  # 1 giây = 16000*2 bytes
                            print(f"[Whisper] ⚠️  Audio quá ngắn ({duration_s:.1f}s) → bỏ qua")
                            transcript = ""
                            audio_chunk_count = 0
                            audio_buffer = []
                            continue

                        # Ghi vào file WAV tạm (16kHz, 1 channel, 16-bit)
                        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp_wav:
                            wav_path = tmp_wav.name
                            with wave.open(tmp_wav, 'wb') as wf:
                                wf.setnchannels(1)
                                wf.setsampwidth(2)  # 16-bit = 2 bytes
                                wf.setframerate(16000)
                                wf.writeframes(raw_pcm)

                        # Chạy Whisper STT (sync vì model không async)
                        loop = asyncio.get_event_loop()

                        duration_s = len(raw_pcm) / (16000 * 2)  # 16kHz, 16-bit=2bytes
                        print(f"[Whisper] 🎙️  Audio dài: {duration_s:.2f}s | {audio_chunk_count} chunks | {len(raw_pcm):,} bytes")
                        print(f"[Whisper] 🤖 Đang chạy AI phân tích...")

                        segments_gen, info = await loop.run_in_executor(
                            None,
                            lambda: whisper_model.transcribe(wav_path, language="vi", beam_size=5)
                        )

                        # Collect & log từng segment với timestamp
                        all_segments = []
                        print(f"[Whisper] 📊 Ngôn ngữ phát hiện: {info.language} (confidence: {info.language_probability:.0%})")
                        print(f"[Whisper] 📝 Phân tích từng đoạn:")
                        for seg in segments_gen:
                            all_segments.append(seg)
                            print(f"          [{seg.start:.1f}s → {seg.end:.1f}s] '{seg.text.strip()}'")

                        transcript = " ".join(seg.text.strip() for seg in all_segments).strip()
                        os.unlink(wav_path)

                        print(f"[Whisper] ✅ Transcript gốc: '{transcript}'")

                        # ── Lọc Whisper hallucination ────────────────────────
                        HALLUCINATION_BLACKLIST = [
                            "hãy đăng ký", "đăng ký kênh", "ủng hộ kênh",
                            "cảm ơn bạn", "like và subscribe", "chúc các bạn",
                            "xin chào các bạn", "hẹn gặp lại",
                        ]
                        is_hallucination = any(h in transcript.lower() for h in HALLUCINATION_BLACKLIST)
                        if is_hallucination:
                            print(f"[Whisper] 🚫 Hallucination phát hiện → bỏ qua")
                            transcript = ""
                        else:
                            product_names = [p.get("productName", "") for p in products_db]
                            transcript = await llm_correct_transcript(transcript, product_names)
                            print(f"[Groq] ✅ Final transcript: '{transcript}'")
                        # ────────────────────────────────────────────────────
                    except Exception as e:
                        print(f"[Whisper] Lỗi STT: {e}")
                        transcript = ""

                # Fallback nếu Whisper trả về rỗng
                if not transcript:
                    transcript = "không nhận diện được giọng nói"

                # ── Kiểm tra Stop Word ──────────────────────────────────────
                STOP_WORDS = {"hết", "xong", "dừng", "thôi", "tắt", "kết thúc", "stop", "done"}
                transcript_clean = transcript.lower().strip().rstrip(".,!?")

                # Nếu transcript chỉ là stop word → tắt mic, không xử lý đơn
                if transcript_clean in STOP_WORDS:
                    print(f"[WS] 🛑 Stop word phát hiện: '{transcript_clean}' → gửi stop_voice")
                    await websocket.send_json({"type": "stop_voice", "trigger": transcript_clean})
                    audio_chunk_count = 0
                    audio_buffer = []
                    continue

                # Nếu câu kết thúc bằng stop word thì strip nó đi rồi tiếp tục xử lý đơn
                # Ví dụ: "cho 1 trà sữa size m hết" → "cho 1 trà sữa size m"
                for sw in STOP_WORDS:
                    if transcript_clean.endswith(sw):
                        transcript = transcript[:transcript_clean.rfind(sw)].strip()
                        print(f"[WS] ✂️  Cắt stop word '{sw}' → còn: '{transcript}'")
                        break
                # ────────────────────────────────────────────────────────────

                await websocket.send_json({"type": "transcript", "text": transcript})

                nlp_result = nlu_engine_extract_json(transcript, products_db)
                print(f"[WS] NLP result: {json.dumps(nlp_result, ensure_ascii=False)}")
                await websocket.send_json({"type": "nlp_result", "data": nlp_result})

                # Reset cho lần nói tiếp theo
                audio_chunk_count = 0
                audio_buffer = []


    except WebSocketDisconnect:
        print("[WS] Kết nối đã đóng.")
    except Exception as e:
        print(f"[WS] Lỗi: {e}")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
