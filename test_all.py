#!/usr/bin/env python3
"""
Test đầy đủ — bao gồm auth handshake với shopId/token thật
"""
import asyncio, json, websockets

WS_URL = "ws://localhost:8000/api/ai/stream"
GREEN  = "\033[92m"; RED = "\033[91m"; YELLOW = "\033[93m"
BLUE   = "\033[94m"; BOLD = "\033[1m"; RESET = "\033[0m"

def ph(t):  print(f"\n{BOLD}{BLUE}{'='*60}\n  {t}\n{'='*60}{RESET}")
def ok(m):  print(f"  {GREEN}✅ {m}{RESET}")
def fail(m):print(f"  {RED}❌ {m}{RESET}")
def info(m):print(f"  {YELLOW}ℹ️  {m}{RESET}")
def recv(m):print(f"  {BLUE}← RECV: {m}{RESET}")

async def run_scenario(label, chunks, shop_id="", token=""):
    print(f"\n{BOLD}  📋 {label}{RESET}")
    try:
        async with websockets.connect(WS_URL, open_timeout=3) as ws:
            # ── Bước 1: Gửi auth ──────────────────────────────────────
            await ws.send(json.dumps({"type": "auth", "shopId": shop_id, "token": token}))
            info(f"Gửi auth — shopId={shop_id or '(trống → fallback)'}")

            # Chờ ready
            raw   = await asyncio.wait_for(ws.recv(), timeout=5)
            ready = json.loads(raw)
            recv(json.dumps(ready, ensure_ascii=False))
            if ready.get("type") == "ready":
                src = "API thật" if ready.get("source") == "api" else "Fallback"
                ok(f"Server ready — {src}, {ready.get('productCount')} sản phẩm")
            else:
                fail("Không nhận được ready")
                return False

            # ── Bước 2: Gửi audio chunks ──────────────────────────────
            for i in range(chunks):
                await ws.send(json.dumps({"type": "audio", "data": f"chunk_{i}"}))
            await ws.send(json.dumps({"type": "eof"}))
            ok(f"Gửi {chunks} chunks + EOF")

            # ── Bước 3: Nhận transcript + nlp_result ──────────────────
            transcript_ok = nlp_ok = False
            items = []
            for _ in range(2):
                raw = await asyncio.wait_for(ws.recv(), timeout=6)
                msg = json.loads(raw)
                recv(json.dumps(msg, ensure_ascii=False))
                if msg.get("type") == "transcript":
                    transcript_ok = True
                elif msg.get("type") == "nlp_result":
                    nlp_ok = True
                    items  = msg.get("data", {}).get("items", [])

            if transcript_ok: ok("Nhận transcript")
            else:             fail("Thiếu transcript")
            if nlp_ok:
                ok(f"Nhận nlp_result — {len(items)} sản phẩm")
                for it in items:
                    price = it.get('price', 0)
                    qty   = it.get('quantity', 1)
                    ok(f"  → [{it.get('productId')}] {it.get('name')} x{qty}"
                       f"  — {price:,}đ  |  total: {price*qty:,}đ"
                       + (f"  [size: {it['size']}]"    if it.get('size')    else "")
                       + (f"  [{it['options']}]"       if it.get('options') else ""))
            else:
                fail("Thiếu nlp_result")
            return transcript_ok and nlp_ok and len(items) > 0

    except Exception as e:
        fail(f"Lỗi: {e}")
        return False

async def main():
    print(f"\n{BOLD}🎙️  VOICE AI GATEWAY — FULL TEST (with auth){RESET}")
    print(f"{YELLOW}  Target: {WS_URL}{RESET}")

    results = {}

    # Test 0: kết nối cơ bản
    ph("TEST 0: Kết nối WebSocket")
    try:
        async with websockets.connect(WS_URL, open_timeout=3):
            ok(f"OK — {WS_URL}")
            results["conn"] = True
    except Exception as e:
        fail(str(e)); results["conn"] = False

    if not results["conn"]:
        print(f"\n{RED}Server chưa chạy. Dừng.{RESET}"); return

    # Test 1-A: Auth không có shopId → fallback
    ph("TEST 1-A: Auth KHÔNG có shopId → fallback DB")
    results["1a"] = await run_scenario(
        "Nói ngắn, không auth → Bánh mì", chunks=5)

    # Test 1-B: Auth có shopId giả → API sẽ lỗi → fallback
    ph("TEST 1-B: Auth CÓ shopId (giả) → API lỗi → fallback")
    results["1b"] = await run_scenario(
        "Nói ngắn, shopId giả → fallback", chunks=5,
        shop_id="999", token="fake_token_xyz")

    # Test 2: Nói vừa → Trà sữa + Matcha
    ph("TEST 2: Nói vừa (20 chunks) → Trà sữa + Matcha")
    results["2"] = await run_scenario(
        "Nói vừa 1-2s", chunks=20, shop_id="999", token="fake_token")

    # Test 3: Nói dài → Sinh tố lúa mạch
    ph("TEST 3: Nói dài (35 chunks) → Lúa mạch x2")
    results["3"] = await run_scenario(
        "Nói dài >2s", chunks=35, shop_id="999", token="fake_token")

    # Test 4: Reconnect 3 phiên
    ph("TEST 4: Reconnect 3 phiên liên tiếp")
    ok_count = 0
    for i in range(3):
        try:
            async with websockets.connect(WS_URL, open_timeout=3) as ws:
                await ws.send(json.dumps({"type":"auth","shopId":"","token":""}))
                await asyncio.wait_for(ws.recv(), timeout=5)
                await ws.send(json.dumps({"type":"eof"}))
                await asyncio.wait_for(ws.recv(), timeout=5)
                ok(f"Phiên {i+1}/3 OK")
                ok_count += 1
        except Exception as e:
            fail(f"Phiên {i+1}/3: {e}")
    results["4"] = ok_count == 3

    # ── Tổng kết ───────────────────────────────────────────────────────
    ph("📊 KẾT QUẢ TỔNG HỢP")
    labels = {
        "conn": "Test 0: Kết nối WS",
        "1a":   "Test 1-A: Auth không shopId → fallback",
        "1b":   "Test 1-B: Auth shopId giả → fallback",
        "2":    "Test 2:  Nói vừa → Trà sữa + Matcha",
        "3":    "Test 3:  Nói dài → Lúa mạch x2",
        "4":    "Test 4:  Reconnect 3 phiên",
    }
    passed = sum(1 for v in results.values() if v)
    total  = len(results)
    for k, v in results.items():
        (ok if v else fail)(labels[k])
    print(f"\n  {BOLD}Tổng: {passed}/{total} PASSED{RESET}")
    if passed == total:
        print(f"  {GREEN}{BOLD}🎉 TẤT CẢ PASS!{RESET}")
    else:
        print(f"  {RED}{BOLD}⚠️  {total-passed} test thất bại.{RESET}")

asyncio.run(main())
