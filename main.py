from fastapi import FastAPI, Query, HTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from playwright.async_api import async_playwright
from datetime import datetime, timedelta
from typing import Optional
import base64, re, asyncio, os

app = FastAPI(
    title="Hisse Grafik API",
    description="BIST hisse mum grafikleri – TradingView otomatik screenshot",
    version="1.0.0"
)

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# ─── Zaman aralığı çevirici ───────────────────────────────────────────────────
ARALIK_MAP = {
    "1dk": "1", "1d": "1",
    "3dk": "3", "3d": "3",
    "5dk": "5", "5d": "5",
    "10dk": "10", "10d": "10",
    "15dk": "15", "15d": "15",
    "30dk": "30", "30d": "30",
    "1s": "60", "1saat": "60",
    "4s": "240", "4saat": "240",
    "gunluk": "D", "daily": "D", "1gun": "D",
    "haftalik": "W", "weekly": "W",
}

def normalize(text: str) -> str:
    return (text.lower()
        .replace("ı","i").replace("ü","u").replace("ş","s")
        .replace("ğ","g").replace("ç","c").replace("ö","o")
        .replace(" ",""))

def parse_donem(donem: str):
    """'3ay', '1hafta', '6ay' → (from_ts, to_ts)"""
    now = datetime.now()
    d = normalize(donem)
    birim_gun = {"gun":1,"g":1,"hafta":7,"ay":30,"yil":365}

    m = re.match(r'(\d+)(yil|hafta|gun|ay|g)', d)
    if m:
        sayi, birim = int(m.group(1)), m.group(2)
        gun = sayi * birim_gun.get(birim, 1)
        return int((now - timedelta(days=gun)).timestamp()), int(now.timestamp())

    sabit = {"bugun":1,"1gun":1,"1hafta":7,"1ay":30,"3ay":90,"6ay":180,"1yil":365}
    for anahtar, gun in sabit.items():
        if anahtar in d:
            return int((now - timedelta(days=gun)).timestamp()), int(now.timestamp())
    return None, None

# ─── Playwright ile screenshot ────────────────────────────────────────────────
async def screenshot_al(symbol: str, interval: str, from_ts=None, to_ts=None) -> bytes:
    url = (
        f"https://www.tradingview.com/chart/"
        f"?symbol=BIST:{symbol.upper()}"
        f"&interval={interval}"
        f"&theme=dark"
        f"&style=1"          # mum grafik
        f"&hide_side_toolbar=1"
        f"&hide_top_toolbar=0"
        f"&allow_symbol_change=0"
    )
    if from_ts and to_ts:
        url += f"&from={from_ts}&to={to_ts}"

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox", "--disable-setuid-sandbox",
                "--disable-dev-shm-usage", "--disable-gpu",
                "--no-first-run", "--single-process",
            ]
        )
        ctx = await browser.new_context(
            viewport={"width": 1440, "height": 720},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        )
        page = await ctx.new_page()
        try:
            await page.goto(url, wait_until="networkidle", timeout=40000)
            await page.wait_for_timeout(6000)   # grafik render edilsin

            # Gereksiz popup/banner'ları kapat
            await page.evaluate("""
                document.querySelectorAll(
                    '.tv-dialog, .js-dialog, [class*="dialog"], [class*="popup"], '
                    + '[class*="banner"], [class*="toast"], .tv-notification'
                ).forEach(el => el.remove());
            """)
            await page.wait_for_timeout(500)

            shot = await page.screenshot(full_page=False)
        finally:
            await browser.close()
    return shot

# ─── API Endpoint ─────────────────────────────────────────────────────────────
@app.get("/grafik", summary="Hisse mum grafiği al")
async def grafik_al(
    sembol: str = Query(...,  description="Hisse kodu (THYAO, ASELS, EREGL …)"),
    aralik: str = Query("5dk",description="Zaman aralığı: 1dk 3dk 5dk 15dk 30dk 1s gunluk"),
    tarih:  Optional[str] = Query(None, description="Belirli gün: YYYY-MM-DD"),
    donem:  Optional[str] = Query(None, description="Dönem: 1hafta 1ay 3ay 6ay 1yil"),
):
    """
    TradingView'den BIST hissesinin mum grafiğini PNG olarak base64 döner.
    ChatGPT bu görseli doğrudan analiz edebilir.
    """
    interval = ARALIK_MAP.get(normalize(aralik), "5")
    from_ts = to_ts = None

    if tarih:
        try:
            g = datetime.strptime(tarih, "%Y-%m-%d")
            from_ts = int(g.replace(hour=9,  minute=0).timestamp())
            to_ts   = int(g.replace(hour=18, minute=30).timestamp())
        except ValueError:
            raise HTTPException(400, "Tarih formatı hatalı. YYYY-MM-DD kullanın.")

    elif donem:
        from_ts, to_ts = parse_donem(donem)
        if from_ts:
            gun_sayisi = (to_ts - from_ts) / 86400
            # Uzun dönemlerde kısa interval mantıklı değil → günlüğe geç
            if gun_sayisi > 30 and interval in ["1","3","5","10","15"]:
                interval = "D"

    try:
        png = await screenshot_al(sembol, interval, from_ts, to_ts)
        b64 = base64.b64encode(png).decode()
        return JSONResponse({
            "success":    True,
            "sembol":     sembol.upper(),
            "aralik":     aralik,
            "tarih":      tarih,
            "donem":      donem,
            "kaynak":     "TradingView – BIST",
            "image_base64": b64,
            "image_data_uri": f"data:image/png;base64,{b64}",
        })
    except Exception as e:
        raise HTTPException(500, f"Screenshot alınamadı: {e}")

@app.get("/saglik")
async def saglik():
    return {"durum": "✅ Aktif", "servis": "Hisse Grafik API"}
