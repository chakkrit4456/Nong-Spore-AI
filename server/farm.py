"""Nong Spore AI - แจ้งเตือนผ่าน LINE OA, กฎการแจ้งเตือนที่ผู้ใช้กำหนดเอง, รอบการเพาะ/คาดการณ์เก็บเกี่ยว,
ภาพโรงเรือน และการวิเคราะห์ด้วย AI ที่รวมภาพกับข้อมูลเซนเซอร์ทั้งหมด

ส่วนเว็บ: Blueprint `bp` (ต่อเข้ากับ app.py)
ส่วนตรวจกฎและส่งแจ้งเตือน: run_notifier() (รันเป็น service แยก: python3 app.py --notifier)
"""
import base64
import copy
import hashlib
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, current_app, g, jsonify, request, send_file

bp = Blueprint("farm", __name__)
H = {}  # ฟังก์ชันจาก app.py: q, event, num, openrouter_key, openrouter_model, online_sec

PHOTO_DIR = os.environ.get("PHOTO_DIR", "/var/lib/nong-spore-ai/photos")
TZ_NAME = os.environ.get("APP_TZ", "Asia/Bangkok")
MAX_PHOTO = 8 * 1024 * 1024
LINE_API = "https://api.line.me/v2/bot"
LINE_DATA_API = "https://api-data.line.me/v2/bot"

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS kv (
        k VARCHAR(64) PRIMARY KEY,
        v MEDIUMTEXT NOT NULL,
        updated_at DATETIME NOT NULL
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS line_users (
        user_id VARCHAR(64) PRIMARY KEY,
        name VARCHAR(100) NULL,
        enabled TINYINT(1) NOT NULL DEFAULT 0,
        followed TINYINT(1) NOT NULL DEFAULT 1,
        created_at DATETIME NOT NULL,
        last_seen DATETIME NULL
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS photos (
        id INT AUTO_INCREMENT PRIMARY KEY,
        ts DATETIME NOT NULL,
        file VARCHAR(80) NOT NULL,
        mime VARCHAR(20) NOT NULL,
        size INT NOT NULL,
        note VARCHAR(255) NULL,
        source VARCHAR(10) NOT NULL DEFAULT 'web',
        INDEX idx_ts (ts)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS analyses (
        id INT AUTO_INCREMENT PRIMARY KEY,
        ts DATETIME NOT NULL,
        source VARCHAR(12) NOT NULL,
        photo_ids VARCHAR(100) NULL,
        mode VARCHAR(10) NOT NULL,
        result MEDIUMTEXT NOT NULL,
        INDEX idx_ts (ts)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS notify_log (
        id BIGINT AUTO_INCREMENT PRIMARY KEY,
        ts DATETIME NOT NULL,
        rule VARCHAR(40) NOT NULL,
        msg VARCHAR(1000) NOT NULL,
        ok TINYINT(1) NOT NULL,
        error VARCHAR(255) NULL,
        INDEX idx_ts (ts)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS notify_state (
        k VARCHAR(80) PRIMARY KEY,
        v VARCHAR(255) NULL,
        ts DATETIME NULL
    ) ENGINE=InnoDB""",
]

# ---------------- ชนิดเห็ด / การเก็บเกี่ยว ----------------
SPECIES = {
    # ชื่อ, อุณหภูมิเหมาะสม, ความชื้นเหมาะสม, วันจากเปิดดอกถึงเก็บครั้งแรก, ระยะห่างรุ่นถัดไป (วัน)
    "oyster": {"name": "เห็ดนางฟ้า / นางรม", "t": (25, 30), "h": (80, 90), "first": 7, "flush": 12},
    "straw": {"name": "เห็ดฟาง", "t": (30, 35), "h": (80, 90), "first": 10, "flush": 0},
    "ear": {"name": "เห็ดหูหนู", "t": (25, 32), "h": (80, 90), "first": 12, "flush": 15},
    "lingzhi": {"name": "เห็ดหลินจือ", "t": (25, 30), "h": (85, 95), "first": 75, "flush": 60},
}

# ---------------- กฎการแจ้งเตือน (ผู้ใช้เปิด/ปิดและปรับค่าได้ทุกข้อ) ----------------
RULES = [
    {"id": "temp_high", "group": "สภาพแวดล้อม", "name": "อุณหภูมิสูงเกิน", "urgent": True, "enabled": True,
     "params": {"value": 32, "minutes": 10, "repeat": 60},
     "labels": {"value": "เมื่ออุณหภูมิ ≥ (°C)", "minutes": "ต่อเนื่องนาน (นาที)", "repeat": "เตือนซ้ำทุก (นาที)"}},
    {"id": "temp_low", "group": "สภาพแวดล้อม", "name": "อุณหภูมิต่ำเกิน", "enabled": False,
     "params": {"value": 22, "minutes": 15, "repeat": 120},
     "labels": {"value": "เมื่ออุณหภูมิ ≤ (°C)", "minutes": "ต่อเนื่องนาน (นาที)", "repeat": "เตือนซ้ำทุก (นาที)"}},
    {"id": "hum_low", "group": "สภาพแวดล้อม", "name": "ความชื้นต่ำ (ควรรดน้ำ/พ่นหมอก)", "enabled": True,
     "params": {"value": 72, "minutes": 15, "repeat": 60},
     "labels": {"value": "เมื่อความชื้น ≤ (%)", "minutes": "ต่อเนื่องนาน (นาที)", "repeat": "เตือนซ้ำทุก (นาที)"}},
    {"id": "hum_high", "group": "สภาพแวดล้อม", "name": "ความชื้นสูงเกิน (เสี่ยงเชื้อรา)", "enabled": False,
     "params": {"value": 96, "minutes": 60, "repeat": 180},
     "labels": {"value": "เมื่อความชื้น ≥ (%)", "minutes": "ต่อเนื่องนาน (นาที)", "repeat": "เตือนซ้ำทุก (นาที)"}},
    {"id": "recover", "group": "สภาพแวดล้อม", "name": "แจ้งเมื่อกลับมาปกติ", "enabled": True, "params": {}, "labels": {}},
    {"id": "sensor_error", "group": "อุปกรณ์", "name": "เซนเซอร์อ่านค่าไม่ได้", "urgent": True, "enabled": True,
     "params": {"minutes": 3, "repeat": 120}, "labels": {"minutes": "นานเกิน (นาที)", "repeat": "เตือนซ้ำทุก (นาที)"}},
    {"id": "offline", "group": "อุปกรณ์", "name": "บอร์ดขาดการเชื่อมต่อ", "urgent": True, "enabled": True,
     "params": {"minutes": 5, "repeat": 180}, "labels": {"minutes": "ขาดหายนานเกิน (นาที)", "repeat": "เตือนซ้ำทุก (นาที)"}},
    {"id": "fan_on", "group": "การทำงาน", "name": "เวลาพัดลมเปิด", "enabled": False, "params": {}, "labels": {}},
    {"id": "fan_off", "group": "การทำงาน", "name": "เวลาพัดลมปิด", "enabled": False, "params": {}, "labels": {}},
    {"id": "mist_on", "group": "การทำงาน", "name": "เวลาเครื่องพ่นหมอกเปิด", "enabled": False, "params": {}, "labels": {}},
    {"id": "mist_off", "group": "การทำงาน", "name": "เวลาเครื่องพ่นหมอกปิด", "enabled": False, "params": {}, "labels": {}},
    {"id": "water", "group": "ตารางงาน", "name": "เตือนเวลารดน้ำ (ข้ามถ้าชื้นพอแล้ว)", "enabled": True,
     "params": {"times": "07:00,16:30", "skip_hum": 90},
     "labels": {"times": "เวลา (คั่นด้วย ,)", "skip_hum": "ไม่ต้องเตือนถ้าความชื้น ≥ (%)"}},
    {"id": "vent", "group": "ตารางงาน", "name": "เตือนเปิดระบายอากาศ (ลด CO₂)", "enabled": False,
     "params": {"times": "06:30,18:00"}, "labels": {"times": "เวลา (คั่นด้วย ,)"}},
    {"id": "harvest", "group": "ตารางงาน", "name": "เตือนเก็บเกี่ยว (คาดการณ์จากข้อมูล+ภาพ)", "enabled": True,
     "params": {"days_before": 1, "time": "06:30"},
     "labels": {"days_before": "เตือนล่วงหน้า (วัน)", "time": "เวลาแจ้ง"}},
    {"id": "photo", "group": "ตารางงาน", "name": "เตือนให้ถ่ายรูปโรงเรือน", "enabled": False,
     "params": {"every_days": 2, "time": "09:00"},
     "labels": {"every_days": "ถ้าไม่มีรูปใหม่เกิน (วัน)", "time": "เวลาแจ้ง"}},
    {"id": "daily", "group": "รายงาน", "name": "สรุปประจำวัน + วิเคราะห์ AI (รวมภาพล่าสุด)", "enabled": True,
     "params": {"time": "18:00", "with_photo": 1},
     "labels": {"time": "เวลาส่ง", "with_photo": "แนบภาพล่าสุด (1=ใช่ 0=ไม่)"}},
    {"id": "photo_analysis", "group": "รายงาน", "name": "ส่งผลวิเคราะห์ทุกครั้งที่อัปโหลดภาพ", "enabled": True,
     "params": {}, "labels": {}},
]
RULE_IDS = {r["id"] for r in RULES}
DEFAULT_QUIET = {"enabled": False, "start": "22:00", "end": "06:00"}


# =====================================================================
# เครื่องมือทั่วไป
# =====================================================================
def q(*a, **k):
    return H["q"](*a, **k)


def now_local():
    """เวลาท้องถิ่น (naive) ตรงกับเวลาในฐานข้อมูลที่ตั้งเป็น +07:00"""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(TZ_NAME)).replace(tzinfo=None)
    except Exception:  # noqa: BLE001
        return datetime.utcnow() + timedelta(hours=7)


def kv_get(k, default=None):
    r = q("SELECT v FROM kv WHERE k=%s", (k,), one=True)
    if not r:
        return copy.deepcopy(default)
    try:
        return json.loads(r["v"])
    except ValueError:
        return copy.deepcopy(default)


def kv_set(k, v):
    q("""INSERT INTO kv (k, v, updated_at) VALUES (%s,%s,NOW())
         ON DUPLICATE KEY UPDATE v=VALUES(v), updated_at=NOW()""", (k, json.dumps(v, ensure_ascii=False)))


def st_get(k):
    r = q("SELECT v, ts FROM notify_state WHERE k=%s", (k,), one=True)
    return (r["v"], r["ts"]) if r else (None, None)


def st_set(k, v=None, ts=None):
    q("""INSERT INTO notify_state (k, v, ts) VALUES (%s,%s,%s)
         ON DUPLICATE KEY UPDATE v=VALUES(v), ts=VALUES(ts)""", (k, v, ts or now_local()))


def st_del(k):
    q("DELETE FROM notify_state WHERE k=%s", (k,))


def parse_hhmm(s):
    m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", str(s or ""))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return int(m.group(1)), int(m.group(2))


def fmt_num(v, d=1):
    return "-" if v is None else f"{float(v):.{d}f}"


def thai_date(d):
    months = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
    return f"{d.day} {months[d.month - 1]} {d.year + 543}"


# =====================================================================
# ค่าตั้งค่า
# =====================================================================
def line_cfg():
    c = kv_get("line", {}) or {}
    c["token"] = os.environ.get("LINE_CHANNEL_TOKEN") or c.get("token", "")
    c["secret"] = os.environ.get("LINE_CHANNEL_SECRET") or c.get("secret", "")
    return c


def notify_cfg():
    saved = kv_get("notify", {}) or {}
    rules = []
    for d in RULES:
        r = copy.deepcopy(d)
        s = (saved.get("rules") or {}).get(d["id"]) or {}
        if "enabled" in s:
            r["enabled"] = bool(s["enabled"])
        for k in r["params"]:
            if k in (s.get("params") or {}):
                r["params"][k] = s["params"][k]
        rules.append(r)
    return {"rules": rules, "custom": saved.get("custom") or [],
            "quiet": {**DEFAULT_QUIET, **(saved.get("quiet") or {})},
            "broadcast": bool(saved.get("broadcast"))}


def rule(cfg, rid):
    return next(r for r in cfg["rules"] if r["id"] == rid)


def crop_cfg():
    c = kv_get("crop", {}) or {}
    st = q("SELECT species FROM device_state WHERE id=1", one=True)
    c.setdefault("species", (st or {}).get("species") or "oyster")
    c.setdefault("start", None)
    c.setdefault("bags", None)
    c.setdefault("note", "")
    c.setdefault("harvests", [])
    return c


# =====================================================================
# ข้อมูลรวมจากเซนเซอร์ (ใช้ทั้งกฎ การวิเคราะห์ และข้อความ LINE)
# =====================================================================
def current():
    num = H["num"]
    s = q("SELECT *, TIMESTAMPDIFF(SECOND, last_seen, NOW()) AS age FROM device_state WHERE id=1", one=True) or {}
    r = q("SELECT * FROM readings ORDER BY id DESC LIMIT 1", one=True)
    ok = q("SELECT temp, hum, ts FROM readings WHERE sensor_ok=1 ORDER BY id DESC LIMIT 1", one=True)
    age = s.get("age")
    return {
        "online": age is not None and age < H["online_sec"],
        "age": age,
        "lastSeen": s.get("last_seen"),
        "sensorOk": bool(r["sensor_ok"]) if r else False,
        "temp": num(ok["temp"]) if ok else None,
        "hum": num(ok["hum"]) if ok else None,
        "fan": bool(r["fan"]) if r else None,
        "mist": None if not r or r.get("mist") is None else bool(r["mist"]),
        "auto": bool(s.get("auto_mode", 1)),
        "tempOn": num(s.get("temp_on")), "tempOff": num(s.get("temp_off")),
        "species": s.get("species") or "oyster",
    }


def stats(hours):
    num = H["num"]
    a = q("""SELECT MIN(temp) tmin, AVG(temp) tavg, MAX(temp) tmax, MIN(hum) hmin, AVG(hum) havg, MAX(hum) hmax,
                    AVG(fan) fan, AVG(mist) mist, COUNT(*) n
             FROM readings WHERE ts >= NOW() - INTERVAL %s HOUR AND sensor_ok=1""", (hours,), one=True) or {}
    return {k: (num(v) if k != "n" else v) for k, v in a.items()}


def env_since(start):
    """ค่าเฉลี่ยตั้งแต่วันเปิดดอก ใช้ปรับการคาดการณ์วันเก็บเกี่ยว"""
    num = H["num"]
    a = q("SELECT AVG(temp) t, AVG(hum) h, COUNT(*) n FROM readings WHERE ts >= %s AND sensor_ok=1",
          (start,), one=True) or {}
    return num(a.get("t")), num(a.get("h")), a.get("n") or 0


# =====================================================================
# คาดการณ์วันเก็บเกี่ยว: แบบจำลองตามชนิดเห็ด + สภาพแวดล้อมจริง + ผลวิเคราะห์ภาพล่าสุด
# =====================================================================
def harvest_forecast():
    crop = crop_cfg()
    sp = SPECIES.get(crop["species"], SPECIES["oyster"])
    today = now_local().date()
    out = {"species": crop["species"], "speciesName": sp["name"], "start": crop.get("start"),
           "next": None, "daysLeft": None, "method": None, "basis": [], "factor": 1.0}
    if not crop.get("start"):
        out["basis"].append("ยังไม่ได้ตั้งวันเปิดดอก/วันเริ่มรอบการเพาะ")
        return out
    try:
        start = date.fromisoformat(crop["start"])
    except ValueError:
        out["basis"].append("วันเริ่มรอบการเพาะไม่ถูกต้อง")
        return out

    t, h, n = env_since(datetime.combine(start, datetime.min.time()))
    factor = 1.0
    if n and t is not None:
        lo, hi = sp["t"]
        factor += 0.07 * max(0, lo - t) + 0.05 * max(0, t - hi)
        hlo = sp["h"][0]
        if h is not None:
            factor += 0.015 * max(0, hlo - h)
        out["basis"].append(f"เฉลี่ยตั้งแต่เปิดดอก {t:.1f}°C ความชื้น {h:.0f}% ({n} ค่า)")
    factor = min(factor, 1.8)
    out["factor"] = round(factor, 2)

    dates = [start + timedelta(days=round(sp["first"] * factor))]
    if sp["flush"]:
        for _ in range(5):
            dates.append(dates[-1] + timedelta(days=round(sp["flush"] * factor)))
    nxt = next((d for d in dates if d >= today), None)
    method = "model"
    # ผลวิเคราะห์ภาพที่ใหม่ไม่เกิน 3 วันและมั่นใจพอ มีน้ำหนักมากกว่าแบบจำลอง
    a = q("""SELECT ts, result FROM analyses WHERE photo_ids IS NOT NULL AND photo_ids<>''
             AND ts >= NOW() - INTERVAL 3 DAY ORDER BY id DESC LIMIT 1""", one=True)
    if a:
        try:
            res = json.loads(a["result"])
            days, conf = res.get("harvest_in_days"), float(res.get("harvest_confidence") or 0)
            if isinstance(days, (int, float)) and 0 <= days <= 120 and conf >= 0.5:
                ai_date = a["ts"].date() + timedelta(days=round(days))
                if ai_date >= today:
                    nxt, method = ai_date, "photo"
                    out["basis"].append(f"ภาพเมื่อ {thai_date(a['ts'].date())}: AI ประเมินอีก {days:g} วัน (มั่นใจ {conf:.0%})")
        except (ValueError, TypeError):
            pass
    if nxt:
        out.update(next=nxt.isoformat(), daysLeft=(nxt - today).days, method=method)
    out["basis"].insert(0, f"{sp['name']}: เปิดดอก {thai_date(start)} ปกติเก็บได้ใน ~{sp['first']} วัน"
                           + (f" และรุ่นถัดไปทุก ~{sp['flush']} วัน" if sp["flush"] else ""))
    if factor > 1.02:
        out["basis"].append(f"สภาพแวดล้อมไม่เหมาะ ช้ากว่าปกติประมาณ {round((factor - 1) * 100)}%")
    return out


# =====================================================================
# LINE Messaging API
# =====================================================================
def _line_call(path, body=None, token=None, method="POST", base=LINE_API, raw=False):
    token = token or line_cfg()["token"]
    if not token:
        raise RuntimeError("ยังไม่ได้ตั้งค่า Channel access token")
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
    req = urllib.request.Request(base + path, data=data, method=method, headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            out = r.read()
            return out if raw else (json.loads(out) if out else {})
    except urllib.error.HTTPError as e:
        msg = e.read()[:300].decode("utf-8", "replace")
        raise RuntimeError(f"LINE ตอบ {e.code}: {msg}") from None


def public_url():
    return (line_cfg().get("publicUrl") or os.environ.get("PUBLIC_URL") or "").rstrip("/")


def photo_sig(pid):
    return hmac.new(current_app.secret_key if isinstance(current_app.secret_key, bytes)
                    else str(current_app.secret_key).encode(), f"photo:{pid}".encode(), hashlib.sha256).hexdigest()[:32]


def photo_public_url(pid):
    base = public_url()
    return f"{base}/line-img/{pid}-{photo_sig(pid)}.jpg" if base.startswith("https://") else None


def line_messages(text, photo_id=None):
    msgs = [{"type": "text", "text": text[:4900]}]
    url = photo_public_url(photo_id) if photo_id else None
    if url:
        msgs.append({"type": "image", "originalContentUrl": url, "previewImageUrl": url})
    return msgs


def in_quiet(cfg):
    qt = cfg["quiet"]
    if not qt.get("enabled"):
        return False
    s, e = parse_hhmm(qt.get("start")), parse_hhmm(qt.get("end"))
    if not s or not e:
        return False
    n = now_local()
    cur = n.hour * 60 + n.minute
    a, b = s[0] * 60 + s[1], e[0] * 60 + e[1]
    return (a <= cur < b) if a < b else (cur >= a or cur < b)


def send_line(rule_id, text, photo_id=None, urgent=False, cfg=None, force=False):
    """ส่งถึงผู้รับที่เปิดไว้ (หรือ broadcast ถึงเพื่อนทุกคน) บันทึกผลลง notify_log"""
    cfg = cfg or notify_cfg()
    if not force and not urgent and in_quiet(cfg):
        q("INSERT INTO notify_log (ts, rule, msg, ok, error) VALUES (NOW(),%s,%s,0,%s)",
          (rule_id, text[:1000], "ช่วงงดแจ้งเตือน"))
        return False
    msgs = line_messages("🍄 น้องสปอร์แจ้ง\n" + text, photo_id)
    err = None
    try:
        if cfg["broadcast"]:
            _line_call("/message/broadcast", {"messages": msgs})
        else:
            users = q("SELECT user_id FROM line_users WHERE enabled=1 AND followed=1")
            if not users:
                raise RuntimeError("ยังไม่มีผู้รับที่เปิดรับแจ้งเตือน")
            ids = [u["user_id"] for u in users]
            for i in range(0, len(ids), 500):
                _line_call("/message/multicast", {"to": ids[i:i + 500], "messages": msgs})
    except Exception as e:  # noqa: BLE001
        err = str(e)[:255]
    q("INSERT INTO notify_log (ts, rule, msg, ok, error) VALUES (NOW(),%s,%s,%s,%s)",
      (rule_id, text[:1000], err is None, err))
    return err is None


def line_reply(token, text, photo_id=None):
    try:
        _line_call("/message/reply", {"replyToken": token, "messages": line_messages(text, photo_id)})
    except Exception as e:  # noqa: BLE001
        current_app.logger.warning("line reply failed: %s", e)


# =====================================================================
# ภาพโรงเรือน
# =====================================================================
def save_photo(raw, note="", source="web"):
    if len(raw) > MAX_PHOTO:
        raise ValueError("ภาพใหญ่เกิน 8 MB")
    if raw[:3] == b"\xff\xd8\xff":
        mime, ext = "image/jpeg", "jpg"
    elif raw[:8] == b"\x89PNG\r\n\x1a\n":
        mime, ext = "image/png", "png"
    elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        mime, ext = "image/webp", "webp"
    else:
        raise ValueError("รองรับเฉพาะภาพ JPG, PNG หรือ WEBP")
    os.makedirs(PHOTO_DIR, exist_ok=True)
    name = f"{now_local():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:10]}.{ext}"
    with open(os.path.join(PHOTO_DIR, name), "wb") as f:
        f.write(raw)
    q("INSERT INTO photos (ts, file, mime, size, note, source) VALUES (NOW(),%s,%s,%s,%s,%s)",
      (name, mime, len(raw), (note or "")[:255], source))
    return q("SELECT LAST_INSERT_ID() AS id", one=True)["id"]


def photo_row(pid):
    return q("SELECT * FROM photos WHERE id=%s", (pid,), one=True)


def photo_json(r):
    return {"id": r["id"], "ts": r["ts"].isoformat(), "note": r["note"] or "", "size": r["size"],
            "source": r["source"], "url": f"/api/photos/{r['id']}/img"}


# =====================================================================
# วิเคราะห์ด้วย AI (ภาพ + ข้อมูลทั้งหมด) / สำรองด้วยกฎ ถ้าไม่มี AI
# =====================================================================
ANALYZE_PROMPT = """คุณคือผู้เชี่ยวชาญการเพาะเห็ดและที่ปรึกษาโรงเรือนของระบบ Nong Spore AI
วิเคราะห์ข้อมูลเซนเซอร์ ประวัติ เหตุการณ์ รอบการเพาะ และภาพโรงเรือน/ดอกเห็ดที่แนบมา (ถ้ามี) รวมกัน
ดูจากภาพ: ระยะการเจริญ (เส้นใยเดิน/ตุ่มดอก/ดอกอ่อน/พร้อมเก็บ/เลยระยะ), ขนาดและสีดอก, ขอบหมวกเริ่มม้วนขึ้นหรือยัง,
ก้านยาวผิดปกติ (CO₂ สูง), ดอกแห้ง/แตก (ชื้นต่ำ), ราเขียว/ราดำ/ก้อนเสีย, ความสะอาด แสง และการระบายอากาศ
ตอบเป็น JSON อย่างเดียว ห้ามมีข้อความอื่น ใช้ภาษาไทยที่เข้าใจง่าย:
{"summary":"สรุป 2-3 ประโยค","condition":"ดี|พอใช้|ต้องแก้ไข","stage":"ระยะการเจริญที่เห็น หรือ ไม่มีภาพ",
 "problems":["ปัญหาที่พบ"],"actions":["สิ่งที่ควรทำวันนี้ เรียงตามความสำคัญ"],
 "water":"คำแนะนำการรดน้ำ/พ่นหมอกวันนี้ (กี่ครั้ง ช่วงไหน)","ventilation":"คำแนะนำพัดลม/ระบายอากาศ",
 "harvest_in_days":จำนวนวันโดยประมาณจนเก็บได้ (0=เก็บได้เลย, null=ประเมินไม่ได้),"harvest_confidence":0.0-1.0,
 "harvest_note":"เหตุผลสั้นๆ"}
ห้ามแต่งตัวเลขที่ไม่มีในข้อมูล ถ้าไม่มีภาพให้ประเมินการเก็บเกี่ยวจากแบบจำลองที่ให้ไว้และใส่ความมั่นใจต่ำ"""


def gather_context():
    cur = current()
    crop = crop_cfg()
    sp = SPECIES.get(crop["species"], SPECIES["oyster"])
    ev = q("SELECT ts, level, msg FROM events WHERE ts >= NOW() - INTERVAL 24 HOUR ORDER BY id DESC LIMIT 25")
    daily = q("""SELECT DATE(ts) d, ROUND(MIN(temp),1) tmin, ROUND(AVG(temp),1) tavg, ROUND(MAX(temp),1) tmax,
                        ROUND(MIN(hum)) hmin, ROUND(AVG(hum)) havg, ROUND(MAX(hum)) hmax,
                        ROUND(AVG(fan)*100) fan_pct, ROUND(AVG(mist)*100) mist_pct
                 FROM readings WHERE ts >= NOW() - INTERVAL 7 DAY AND sensor_ok=1 GROUP BY DATE(ts) ORDER BY d""")
    hourly = q("""SELECT HOUR(ts) h, ROUND(AVG(temp),1) t, ROUND(AVG(hum)) hu FROM readings
                  WHERE ts >= NOW() - INTERVAL 24 HOUR AND sensor_ok=1 GROUP BY HOUR(ts) ORDER BY MIN(ts)""")
    prev = q("SELECT ts, result FROM analyses ORDER BY id DESC LIMIT 1", one=True)
    return {
        "now": now_local().strftime("%Y-%m-%d %H:%M"),
        "species": sp["name"], "target": {"temp": sp["t"], "hum": sp["h"]},
        "crop": {k: crop.get(k) for k in ("start", "bags", "note", "harvests")},
        "current": {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in cur.items()},
        "last24h": stats(24), "last7d": stats(24 * 7),
        "daily7d": [{**r, "d": r["d"].isoformat()} for r in daily],
        "hourly24h": hourly,
        "events24h": [f"{r['ts']:%H:%M} {r['msg']}" for r in ev],
        "harvestModel": harvest_forecast(),
        "previousAnalysis": json.loads(prev["result"]).get("summary") if prev else None,
    }


def _jsonable(o):
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    try:
        return float(o)
    except (TypeError, ValueError):
        return str(o)


def rule_based(ctx):
    sp = SPECIES.get(crop_cfg()["species"], SPECIES["oyster"])
    c, s24 = ctx["current"], ctx["last24h"]
    t, h = c.get("temp"), c.get("hum")
    problems, actions = [], []
    if not c.get("online"):
        problems.append("บอร์ดไม่ได้ส่งข้อมูลมาในตอนนี้")
        actions.append("ตรวจไฟเลี้ยงและ Wi-Fi ของบอร์ด ESP32")
    if t is not None:
        if t > sp["t"][1]:
            problems.append(f"อุณหภูมิ {t:.1f}°C สูงกว่าช่วงที่เหมาะ ({sp['t'][0]}-{sp['t'][1]}°C)")
            actions.append("เปิดพัดลมระบายอากาศ พรางแสง และรดน้ำหลังคา/พื้นเพื่อลดความร้อน")
        elif t < sp["t"][0]:
            problems.append(f"อุณหภูมิ {t:.1f}°C ต่ำกว่าช่วงที่เหมาะ")
            actions.append("ลดการระบายอากาศช่วงกลางคืน ปิดช่องลมเย็น")
    if h is not None:
        if h < sp["h"][0]:
            problems.append(f"ความชื้น {h:.0f}% ต่ำกว่าที่ต้องการ ({sp['h'][0]}-{sp['h'][1]}%)")
            actions.append("รดน้ำพื้นและผนัง หรือเพิ่มรอบพ่นหมอก ระวังอย่าให้น้ำขังในก้อน")
        elif h > sp["h"][1] + 3:
            problems.append(f"ความชื้น {h:.0f}% สูงเกิน เสี่ยงเชื้อราและดอกเน่า")
            actions.append("เปิดพัดลมระบายอากาศ งดรดน้ำรอบถัดไป")
    if not problems:
        actions.append("สภาพแวดล้อมเหมาะสม รักษาการรดน้ำและระบายอากาศตามปกติ")
    if s24.get("tmax") and s24.get("tmin") and s24["tmax"] - s24["tmin"] > 8:
        problems.append(f"อุณหภูมิแกว่งแรงใน 24 ชม. ({s24['tmin']:.1f}-{s24['tmax']:.1f}°C)")
    hv = ctx["harvestModel"]
    havg = s24.get("havg")
    water = ("ความชื้นเพียงพอ รดน้ำพื้นวันละ 1-2 ครั้งพอ" if havg and havg >= sp["h"][0]
             else "รดน้ำพื้นและผนังวันละ 2-3 ครั้ง ช่วงเช้าและบ่าย")
    return {
        "summary": ("ตอนนี้ " + (f"อุณหภูมิ {t:.1f}°C ความชื้น {h:.0f}% " if t is not None and h is not None else "")
                    + ("มีเรื่องที่ควรแก้ไข" if problems else "สภาพโรงเรือนปกติดี")
                    + (f" คาดว่าเก็บเกี่ยวได้ในอีก {hv['daysLeft']} วัน" if hv.get("daysLeft") is not None else "")),
        "condition": "ต้องแก้ไข" if len(problems) >= 2 else "พอใช้" if problems else "ดี",
        "stage": "ไม่มีการวิเคราะห์ภาพ (ยังไม่ได้ตั้งค่า AI)",
        "problems": problems, "actions": actions, "water": water,
        "ventilation": "เปิดระบายอากาศเช้าและเย็นครั้งละ 15-30 นาที เพื่อลด CO₂",
        "harvest_in_days": hv.get("daysLeft"), "harvest_confidence": 0.3 if hv.get("daysLeft") is not None else 0,
        "harvest_note": "จากแบบจำลองตามชนิดเห็ดและอุณหภูมิที่ผ่านมา",
    }


def ai_call(ctx, photos):
    key, model = H["openrouter_key"], H["openrouter_model"]
    content = [{"type": "text", "text": "ข้อมูลทั้งหมดจากระบบ (JSON):\n"
                + json.dumps(ctx, ensure_ascii=False, default=_jsonable)[:12000]}]
    for p in photos:
        try:
            with open(os.path.join(PHOTO_DIR, p["file"]), "rb") as f:
                b64 = base64.b64encode(f.read()).decode()
        except OSError:
            continue
        content.append({"type": "text", "text": f"ภาพถ่ายเมื่อ {p['ts']:%Y-%m-%d %H:%M}"
                        + (f" หมายเหตุ: {p['note']}" if p.get("note") else "")})
        content.append({"type": "image_url", "image_url": {"url": f"data:{p['mime']};base64,{b64}"}})
    body = json.dumps({"model": model, "max_tokens": 1500, "temperature": 0.2,
                       "messages": [{"role": "system", "content": ANALYZE_PROMPT},
                                    {"role": "user", "content": content}]}).encode()
    req = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions", data=body, method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json", "X-Title": "Nong Spore AI"})
    with urllib.request.urlopen(req, timeout=90) as r:
        text = json.loads(r.read())["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", text, re.S)
    res = json.loads(m.group(0) if m else text)
    if not isinstance(res, dict) or "summary" not in res:
        raise ValueError("AI ตอบไม่อยู่ในรูปแบบที่ต้องการ")
    return res


def analyze(source="manual", photo_ids=None):
    """วิเคราะห์รวม: ภาพที่ระบุ (หรือภาพล่าสุดภายใน 3 วัน สูงสุด 3 ภาพ) + ข้อมูลทั้งหมด"""
    if photo_ids:
        ids = [int(i) for i in photo_ids][:4]
        photos = q(f"SELECT * FROM photos WHERE id IN ({','.join(['%s'] * len(ids))}) ORDER BY ts DESC", ids)
    else:
        photos = q("SELECT * FROM photos WHERE ts >= NOW() - INTERVAL 3 DAY ORDER BY id DESC LIMIT 3")
    ctx = gather_context()
    mode = "basic"
    res = None
    if H["openrouter_key"]:
        try:
            res, mode = ai_call(ctx, photos), "ai"
        except Exception as e:  # noqa: BLE001
            current_app.logger.warning("analysis AI failed: %s", e)
    if res is None:
        res = rule_based(ctx)
        if photos:
            res["stage"] = "มีภาพแต่ยังวิเคราะห์ภาพไม่ได้ (ต้องตั้ง OPENROUTER_API_KEY)"
    pid_str = ",".join(str(p["id"]) for p in photos) if (photos and mode == "ai") else ""
    q("INSERT INTO analyses (ts, source, photo_ids, mode, result) VALUES (NOW(),%s,%s,%s,%s)",
      (source, pid_str, mode, json.dumps(res, ensure_ascii=False, default=_jsonable)))
    aid = q("SELECT LAST_INSERT_ID() AS id", one=True)["id"]
    return analysis_json(q("SELECT * FROM analyses WHERE id=%s", (aid,), one=True))


def analysis_json(r):
    res = json.loads(r["result"])
    return {"id": r["id"], "ts": r["ts"].isoformat(), "source": r["source"], "mode": r["mode"],
            "photoIds": [int(x) for x in (r["photo_ids"] or "").split(",") if x], **res}


def analysis_text(a, title="ผลวิเคราะห์โรงเรือน"):
    lines = [f"📋 {title} ({a.get('condition', '-')})", a.get("summary", "")]
    if a.get("stage") and "ไม่มี" not in a["stage"]:
        lines.append(f"🍄 ระยะดอกเห็ด: {a['stage']}")
    if a.get("problems"):
        lines.append("⚠️ ที่พบ:\n" + "\n".join(f"• {p}" for p in a["problems"][:5]))
    if a.get("actions"):
        lines.append("✅ ควรทำ:\n" + "\n".join(f"{i}. {p}" for i, p in enumerate(a["actions"][:5], 1)))
    if a.get("water"):
        lines.append(f"💧 รดน้ำ: {a['water']}")
    if a.get("ventilation"):
        lines.append(f"🌀 ระบายอากาศ: {a['ventilation']}")
    hv = harvest_forecast()
    if hv.get("next"):
        lines.append(f"🧺 คาดว่าเก็บเกี่ยวได้: {thai_date(date.fromisoformat(hv['next']))} (อีก {hv['daysLeft']} วัน)")
    return "\n".join(x for x in lines if x)


def status_text():
    c, s = current(), stats(24)
    on = lambda v: "-" if v is None else ("ทำงาน" if v else "หยุด")  # noqa: E731
    return "\n".join([
        f"📡 บอร์ด: {'ออนไลน์' if c['online'] else 'ออฟไลน์'}" + ("" if c["sensorOk"] else " (เซนเซอร์มีปัญหา)"),
        f"🌡️ อุณหภูมิ {fmt_num(c['temp'])}°C  💧 ความชื้น {fmt_num(c['hum'], 0)}%",
        f"🌀 พัดลม {on(c['fan'])}  ☁️ พ่นหมอก {on(c['mist'])}  ({'อัตโนมัติ' if c['auto'] else 'สั่งเอง'})",
        f"24 ชม.: {fmt_num(s.get('tmin'))}-{fmt_num(s.get('tmax'))}°C, ความชื้นเฉลี่ย {fmt_num(s.get('havg'), 0)}%",
    ])


# =====================================================================
# ตัวตรวจกฎ (รันทุก 30 วินาทีใน service แยก)
# =====================================================================
def _due(key, hhmm, n, window=15):
    """ถึงเวลาที่ตั้งไว้ของวันนี้แล้ว (ภายใน window นาที) และยังไม่ได้ส่ง"""
    t = parse_hhmm(hhmm)
    if not t:
        return False
    at = n.replace(hour=t[0], minute=t[1], second=0, microsecond=0)
    if not (at <= n < at + timedelta(minutes=window)):
        return False
    k = f"{key}:{n:%Y-%m-%d}:{t[0]:02d}{t[1]:02d}"
    if st_get(k)[1]:
        return False
    st_set(k, "sent")
    return True


def _condition(cfg, rid, active, text_on, text_off=None, hold=None):
    """แจ้งเมื่อเงื่อนไขเป็นจริงต่อเนื่องนาน params.minutes (hold ใช้แทนเมื่อเงื่อนไขนับเวลาเองแล้ว)"""
    r = rule(cfg, rid)
    key = f"cond:{rid}"
    since_v, since = st_get(key)
    n = now_local()
    if not r["enabled"]:
        if since:
            st_del(key)
        return
    if active:
        if not since:
            st_set(key, "", n)
            return
        mins = float(r["params"].get("minutes", 0) or 0) if hold is None else hold
        if (n - since).total_seconds() < mins * 60:
            return
        last_v, last = st_get(f"sent:{rid}")
        rep = float(r["params"].get("repeat", 60) or 60)
        if last and since_v == "alerted" and (n - last).total_seconds() < rep * 60:
            return
        send_line(rid, text_on, urgent=r.get("urgent", False), cfg=cfg)
        st_set(f"sent:{rid}", "", n)
        st_set(key, "alerted", since)
    elif since:
        st_del(key)
        if since_v == "alerted" and text_off and rule(cfg, "recover")["enabled"]:
            send_line(f"{rid}_ok", text_off, cfg=cfg)


def check_rules():
    cfg = notify_cfg()
    if not line_cfg().get("token"):
        return
    c = current()
    n = now_local()
    p = lambda rid: rule(cfg, rid)["params"]  # noqa: E731
    live = c["online"] and c["sensorOk"]
    t, h = c["temp"], c["hum"]

    # --- สภาพแวดล้อม (นับเฉพาะตอนข้อมูลสด) ---
    _condition(cfg, "temp_high", live and t is not None and t >= float(p("temp_high")["value"]),
               f"🔥 อุณหภูมิสูง {fmt_num(t)}°C (เกณฑ์ {p('temp_high')['value']}°C)\nควรเปิดพัดลม พรางแสง หรือรดน้ำหลังคาเพื่อลดความร้อน",
               f"✅ อุณหภูมิกลับมาปกติแล้ว {fmt_num(t)}°C")
    _condition(cfg, "temp_low", live and t is not None and t <= float(p("temp_low")["value"]),
               f"🥶 อุณหภูมิต่ำ {fmt_num(t)}°C (เกณฑ์ {p('temp_low')['value']}°C)\nควรลดการระบายอากาศ ปิดช่องลมเย็น",
               f"✅ อุณหภูมิกลับมาปกติแล้ว {fmt_num(t)}°C")
    _condition(cfg, "hum_low", live and h is not None and h <= float(p("hum_low")["value"]),
               f"💧 ความชื้นต่ำ {fmt_num(h, 0)}% (เกณฑ์ {p('hum_low')['value']}%)\nควรรดน้ำพื้น/ผนัง หรือตรวจน้ำในเครื่องพ่นหมอก",
               f"✅ ความชื้นกลับมาปกติแล้ว {fmt_num(h, 0)}%")
    _condition(cfg, "hum_high", live and h is not None and h >= float(p("hum_high")["value"]),
               f"🌫️ ความชื้นสูงเกิน {fmt_num(h, 0)}% เสี่ยงเชื้อรา\nควรเปิดพัดลมระบายอากาศ งดรดน้ำรอบถัดไป",
               f"✅ ความชื้นกลับมาปกติแล้ว {fmt_num(h, 0)}%")
    # --- อุปกรณ์ ---
    _condition(cfg, "sensor_error", c["online"] and not c["sensorOk"],
               "⚠️ อ่านค่าเซนเซอร์ DHT11 ไม่ได้ บอร์ดคงสถานะพัดลม/พ่นหมอกไว้ ให้ตรวจสายเซนเซอร์",
               "✅ เซนเซอร์กลับมาอ่านค่าได้แล้ว")
    off_min = float(p("offline").get("minutes", 5) or 5)
    _condition(cfg, "offline", c["lastSeen"] is not None and (c["age"] or 0) >= off_min * 60,
               f"📴 บอร์ด ESP32 ขาดการเชื่อมต่อมาแล้ว {int((c['age'] or 0) // 60)} นาที\nตรวจไฟเลี้ยงและ Wi-Fi ของบอร์ด",
               "✅ บอร์ด ESP32 กลับมาออนไลน์แล้ว", hold=0)

    # --- เหตุการณ์ พัดลม / พ่นหมอก ---
    for dev, name in (("fan", "พัดลม"), ("mist", "เครื่องพ่นหมอก")):
        val = c[dev]
        if val is None or not c["online"]:
            continue
        prev, _ = st_get(f"dev:{dev}")
        st_set(f"dev:{dev}", "1" if val else "0")
        if prev is None or prev == ("1" if val else "0"):
            continue
        rid = f"{dev}_{'on' if val else 'off'}"
        if rule(cfg, rid)["enabled"]:
            send_line(rid, f"{'🟢' if val else '⚪'} {name}{'เปิด' if val else 'ปิด'}แล้ว ({'อัตโนมัติ' if c['auto'] else 'สั่งเอง'})\n"
                           f"อุณหภูมิ {fmt_num(t)}°C ความชื้น {fmt_num(h, 0)}%", cfg=cfg)

    # --- ตารางงาน ---
    r = rule(cfg, "water")
    if r["enabled"]:
        for tm in str(r["params"].get("times", "")).split(","):
            if _due("water", tm, n):
                skip = float(r["params"].get("skip_hum", 101) or 101)
                if live and h is not None and h >= skip:
                    q("INSERT INTO notify_log (ts, rule, msg, ok, error) VALUES (NOW(),'water',%s,1,%s)",
                      (f"ข้ามการเตือนรดน้ำ {tm.strip()}", f"ความชื้น {h:.0f}% ≥ {skip:g}%"))
                else:
                    sp = SPECIES.get(crop_cfg()["species"], SPECIES["oyster"])
                    send_line("water", f"🚿 ถึงเวลารดน้ำ ({tm.strip()})\nตอนนี้ความชื้น {fmt_num(h, 0)}% อุณหภูมิ {fmt_num(t)}°C\n"
                                       f"เป้าหมาย{sp['name']} ความชื้น {sp['h'][0]}-{sp['h'][1]}%\n"
                                       "รดพื้นและผนัง/พ่นละอองรอบก้อน อย่าให้น้ำขังปากถุง", cfg=cfg)
    r = rule(cfg, "vent")
    if r["enabled"]:
        for tm in str(r["params"].get("times", "")).split(","):
            if _due("vent", tm, n):
                send_line("vent", f"🌀 ถึงเวลาระบายอากาศ ({tm.strip()})\nเปิดประตู/พัดลม 15-30 นาที เพื่อลด CO₂ ดอกจะบานสวย ก้านไม่ยาว", cfg=cfg)

    r = rule(cfg, "harvest")
    if r["enabled"] and _due("harvest", r["params"].get("time", "06:30"), n):
        hv = harvest_forecast()
        before = int(float(r["params"].get("days_before", 1) or 0))
        if hv.get("daysLeft") is not None and hv["daysLeft"] <= before:
            when = "วันนี้" if hv["daysLeft"] <= 0 else f"อีก {hv['daysLeft']} วัน ({thai_date(date.fromisoformat(hv['next']))})"
            photo = q("SELECT id FROM photos ORDER BY id DESC LIMIT 1", one=True)
            send_line("harvest", f"🧺 {hv['speciesName']} พร้อมเก็บเกี่ยว{when}\n" + "\n".join(hv["basis"])
                      + "\nเก็บตอนขอบหมวกยังงุ้มลง ก่อนแผ่บานเต็มที่ เก็บช่วงเช้าจะได้ดอกสดน้ำหนักดี",
                      photo_id=photo["id"] if photo else None, cfg=cfg)

    r = rule(cfg, "photo")
    if r["enabled"] and _due("photo", r["params"].get("time", "09:00"), n):
        days = float(r["params"].get("every_days", 2) or 2)
        last = q("SELECT MAX(ts) t FROM photos", one=True)["t"]
        if not last or (n - last).total_seconds() >= days * 86400:
            send_line("photo", "📸 ถ่ายรูปโรงเรือนและดอกเห็ดให้น้องสปอร์หน่อยครับ\n"
                               "ส่งรูปเข้ามาในแชทนี้ได้เลย หรืออัปโหลดในหน้าเว็บ น้องสปอร์จะวิเคราะห์ให้แม่นยำขึ้น", cfg=cfg)

    r = rule(cfg, "daily")
    if r["enabled"] and _due("daily", r["params"].get("time", "18:00"), n, window=30):
        a = analyze("daily")
        photo = q("SELECT id FROM photos WHERE ts >= NOW() - INTERVAL 3 DAY ORDER BY id DESC LIMIT 1", one=True)
        send_line("daily", "สรุปประจำวัน\n" + status_text() + "\n\n" + analysis_text(a, "วิเคราะห์ประจำวัน"),
                  photo_id=photo["id"] if (photo and str(r["params"].get("with_photo", 1)) != "0") else None, cfg=cfg)

    # --- เตือนความจำที่ผู้ใช้สร้างเอง ---
    for cu in cfg["custom"]:
        if not cu.get("enabled", True) or not cu.get("text"):
            continue
        days = cu.get("days") or [0, 1, 2, 3, 4, 5, 6]
        if n.weekday() in [int(d) for d in days] and _due(f"custom:{cu.get('id')}", cu.get("time"), n):
            send_line("custom", f"⏰ {cu['text']}", cfg=cfg)


def run_notifier(app):
    """ลูปหลักของ service แจ้งเตือน"""
    app.logger.setLevel("INFO")
    print("Nong Spore AI notifier started", flush=True)
    while True:
        try:
            with app.app_context():
                check_rules()
                n = now_local()
                if n.hour == 3 and n.minute < 1:  # ล้างประวัติเก่าวันละครั้ง
                    q("DELETE FROM notify_state WHERE k LIKE '%%:20%%' AND ts < NOW() - INTERVAL 7 DAY")
                    q("DELETE FROM notify_log WHERE ts < NOW() - INTERVAL 90 DAY")
        except Exception as e:  # noqa: BLE001
            print(f"notifier error: {type(e).__name__}: {e}", flush=True)
        time.sleep(30)


# =====================================================================
# Routes
# =====================================================================
def _mask(s):
    return "" if not s else s[:4] + "•" * 8 + s[-4:]


@bp.get("/api/notify/config")
def get_config():
    lc = line_cfg()
    users = q("SELECT * FROM line_users ORDER BY created_at")
    return jsonify({
        "line": {"configured": bool(lc.get("token")), "token": _mask(lc.get("token")), "hasSecret": bool(lc.get("secret")),
                 "publicUrl": public_url(), "fromEnv": bool(os.environ.get("LINE_CHANNEL_TOKEN"))},
        **notify_cfg(),
        "users": [{"id": u["user_id"], "name": u["name"] or "(ไม่ทราบชื่อ)", "enabled": bool(u["enabled"]),
                   "followed": bool(u["followed"]), "since": u["created_at"].isoformat()} for u in users],
    })


@bp.post("/api/notify/config")
def save_config():
    d = request.get_json(silent=True) or {}
    if isinstance(d.get("line"), dict):
        lc = kv_get("line", {}) or {}
        for k in ("token", "secret"):
            v = str(d["line"].get(k) or "").strip()
            if v and "•" not in v:
                lc[k] = v
        if d["line"].get("publicUrl"):
            lc["publicUrl"] = str(d["line"]["publicUrl"]).strip().rstrip("/")[:200]
        if d["line"].get("clear"):
            lc = {"publicUrl": lc.get("publicUrl")}
        kv_set("line", lc)
    saved = kv_get("notify", {}) or {}
    if isinstance(d.get("rules"), list):
        rules = {}
        for r in d["rules"]:
            if not isinstance(r, dict) or r.get("id") not in RULE_IDS:
                continue
            base = next(x for x in RULES if x["id"] == r["id"])
            params = {}
            for k, dv in base["params"].items():
                v = (r.get("params") or {}).get(k, dv)
                if isinstance(dv, (int, float)) and not isinstance(dv, bool):
                    try:
                        v = float(v)
                    except (TypeError, ValueError):
                        v = dv
                else:
                    v = str(v)[:100]
                params[k] = v
            rules[r["id"]] = {"enabled": bool(r.get("enabled")), "params": params}
        saved["rules"] = rules
    if isinstance(d.get("custom"), list):
        saved["custom"] = [{"id": str(c.get("id") or uuid.uuid4().hex[:8])[:16], "text": str(c.get("text", ""))[:300],
                            "time": str(c.get("time", ""))[:5], "enabled": bool(c.get("enabled", True)),
                            "days": [int(x) for x in (c.get("days") or []) if str(x).isdigit() and int(x) < 7]}
                           for c in d["custom"][:30] if isinstance(c, dict) and parse_hhmm(c.get("time"))]
    if isinstance(d.get("quiet"), dict):
        saved["quiet"] = {"enabled": bool(d["quiet"].get("enabled")), "start": str(d["quiet"].get("start", "22:00"))[:5],
                          "end": str(d["quiet"].get("end", "06:00"))[:5]}
    if "broadcast" in d:
        saved["broadcast"] = bool(d["broadcast"])
    kv_set("notify", saved)
    H["event"]("info", "บันทึกการตั้งค่าแจ้งเตือน LINE")
    return get_config()


@bp.post("/api/notify/test")
def test_send():
    d = request.get_json(silent=True) or {}
    text = str(d.get("text") or "ทดสอบการแจ้งเตือนจากเว็บ Nong Spore AI สำเร็จแล้วครับ 🎉")[:500]
    ok = send_line("test", text + "\n\n" + status_text(), force=True)
    last = q("SELECT error FROM notify_log ORDER BY id DESC LIMIT 1", one=True)
    return jsonify({"ok": ok, "error": None if ok else (last or {}).get("error")}), (200 if ok else 400)


@bp.put("/api/notify/users/<uid>")
def set_user(uid):
    d = request.get_json(silent=True) or {}
    q("UPDATE line_users SET enabled=%s WHERE user_id=%s", (bool(d.get("enabled")), uid))
    return get_config()


@bp.delete("/api/notify/users/<uid>")
def del_user(uid):
    q("DELETE FROM line_users WHERE user_id=%s", (uid,))
    return get_config()


@bp.get("/api/notify/log")
def notify_log():
    rows = q("SELECT ts, rule, msg, ok, error FROM notify_log ORDER BY id DESC LIMIT 50")
    return jsonify([{"ts": r["ts"].isoformat(), "rule": r["rule"], "msg": r["msg"], "ok": bool(r["ok"]),
                     "error": r["error"]} for r in rows])


@bp.get("/api/crop")
def get_crop():
    return jsonify({"crop": crop_cfg(), "harvest": harvest_forecast(),
                    "species": {k: {"name": v["name"], "first": v["first"], "flush": v["flush"]} for k, v in SPECIES.items()}})


@bp.post("/api/crop")
def save_crop():
    d = request.get_json(silent=True) or {}
    c = crop_cfg()
    if d.get("species") in SPECIES:
        c["species"] = d["species"]
        q("UPDATE device_state SET species=%s WHERE id=1", (d["species"],))
    if "start" in d:
        try:
            c["start"] = date.fromisoformat(d["start"]).isoformat() if d["start"] else None
        except (TypeError, ValueError):
            return jsonify(error="วันที่ไม่ถูกต้อง"), 400
    if "bags" in d:
        c["bags"] = int(d["bags"]) if str(d["bags"]).isdigit() else None
    if "note" in d:
        c["note"] = str(d["note"])[:300]
    if d.get("harvested"):
        kg = d.get("kg")
        c["harvests"] = (c.get("harvests") or [])[-30:] + [{"date": now_local().date().isoformat(),
                                                             "kg": float(kg) if str(kg).replace(".", "", 1).isdigit() else None}]
        H["event"]("info", "บันทึกการเก็บเกี่ยว" + (f" {kg} กก." if kg else ""))
    kv_set("crop", c)
    return get_crop()


@bp.get("/api/photos")
def list_photos():
    return jsonify([photo_json(r) for r in q("SELECT * FROM photos ORDER BY id DESC LIMIT 60")])


@bp.post("/api/photos")
def upload_photo():
    d = request.get_json(silent=True) or {}
    m = re.match(r"data:image/[a-z]+;base64,(.+)", str(d.get("image") or ""), re.S)
    if not m:
        return jsonify(error="ไม่พบไฟล์ภาพ"), 400
    try:
        pid = save_photo(base64.b64decode(m.group(1)), d.get("note", ""))
    except (ValueError, base64.binascii.Error) as e:
        return jsonify(error=str(e)), 400
    out = {"photo": photo_json(photo_row(pid))}
    if d.get("analyze"):
        a = analyze("photo", [pid])
        out["analysis"] = a
        if rule(notify_cfg(), "photo_analysis")["enabled"] and line_cfg().get("token"):
            send_line("photo_analysis", analysis_text(a, "วิเคราะห์ภาพใหม่"), photo_id=pid)
    return jsonify(out)


@bp.delete("/api/photos/<int:pid>")
def delete_photo(pid):
    r = photo_row(pid)
    if r:
        try:
            os.remove(os.path.join(PHOTO_DIR, r["file"]))
        except OSError:
            pass
        q("DELETE FROM photos WHERE id=%s", (pid,))
    return jsonify(ok=True)


@bp.get("/api/photos/<int:pid>/img")
def photo_img(pid):
    r = photo_row(pid) or abort(404)
    return send_file(os.path.join(PHOTO_DIR, r["file"]), mimetype=r["mime"], max_age=86400)


@bp.get("/line-img/<int:pid>-<sig>.jpg")
def photo_public(pid, sig):
    """ลิงก์ภาพแบบลงลายเซ็น ให้ LINE ดึงภาพไปแสดงในแชทได้โดยไม่ต้องล็อกอิน"""
    if not hmac.compare_digest(sig, photo_sig(pid)):
        abort(404)
    return photo_img(pid)


@bp.post("/api/analyze")
def analyze_now():
    d = request.get_json(silent=True) or {}
    a = analyze("manual", d.get("photoIds") or None)
    if d.get("send"):
        photo = (a["photoIds"] or [None])[0]
        a["sent"] = send_line("analysis", analysis_text(a), photo_id=photo, force=True)
    return jsonify(a)


@bp.get("/api/analyses")
def list_analyses():
    return jsonify([analysis_json(r) for r in q("SELECT * FROM analyses ORDER BY id DESC LIMIT 20")])


@bp.post("/api/line/webhook")
def line_webhook():
    """รับเหตุการณ์จาก LINE: เพิ่มเพื่อน, ข้อความ (สถานะ/วิเคราะห์), รูปภาพ (บันทึกและวิเคราะห์)"""
    lc = line_cfg()
    body = request.get_data()
    sig = request.headers.get("X-Line-Signature", "")
    if not lc.get("secret"):
        abort(403)
    good = base64.b64encode(hmac.new(lc["secret"].encode(), body, hashlib.sha256).digest()).decode()
    if not hmac.compare_digest(sig, good):
        abort(403)
    for ev in (json.loads(body or b"{}").get("events") or []):
        src = ev.get("source") or {}
        uid = src.get("userId")
        if not uid:
            continue
        if ev.get("type") == "unfollow":
            q("UPDATE line_users SET followed=0, enabled=0 WHERE user_id=%s", (uid,))
            continue
        name = None
        try:
            name = _line_call(f"/profile/{uid}", method="GET").get("displayName")
        except Exception:  # noqa: BLE001
            pass
        q("""INSERT INTO line_users (user_id, name, enabled, followed, created_at, last_seen) VALUES (%s,%s,0,1,NOW(),NOW())
             ON DUPLICATE KEY UPDATE name=COALESCE(VALUES(name), name), followed=1, last_seen=NOW()""", (uid, name))
        u = q("SELECT enabled FROM line_users WHERE user_id=%s", (uid,), one=True)
        token = ev.get("replyToken")
        if ev.get("type") == "follow":
            H["event"]("info", f"มีผู้เพิ่มเพื่อน LINE OA: {name or uid[:8]}")
            line_reply(token, "สวัสดีครับ ผมน้องสปอร์ 🍄\nผู้ดูแลต้องเปิดรับแจ้งเตือนให้คุณในหน้าเว็บ (ส่วนแจ้งเตือน LINE) ก่อนนะครับ\n"
                              "พิมพ์ \"สถานะ\" \"วิเคราะห์\" หรือ \"เก็บเกี่ยว\" หรือส่งรูปโรงเรือนมาได้เลย")
            continue
        if ev.get("type") != "message" or not token:
            continue
        if not u or not u["enabled"]:
            line_reply(token, "บัญชีของคุณยังไม่ได้รับอนุญาต ให้ผู้ดูแลเปิดรับแจ้งเตือนในหน้าเว็บก่อนครับ")
            continue
        msg = ev.get("message") or {}
        if msg.get("type") == "image":
            try:
                raw = _line_call(f"/message/{msg['id']}/content", method="GET", base=LINE_DATA_API, raw=True)
                pid = save_photo(raw, f"ส่งจาก LINE: {name or ''}", "line")
                a = analyze("photo", [pid])
                line_reply(token, analysis_text(a, "วิเคราะห์ภาพที่ส่งมา"))
            except Exception as e:  # noqa: BLE001
                line_reply(token, f"บันทึกภาพไม่สำเร็จ: {e}")
        elif msg.get("type") == "text":
            t = msg.get("text", "")
            if re.search("วิเคราะห์|แนะนำ", t):
                line_reply(token, analysis_text(analyze("line")))
            elif re.search("เก็บเกี่ยว|เก็บเห็ด|harvest", t, re.I):
                hv = harvest_forecast()
                line_reply(token, ("🧺 " + (f"คาดว่าเก็บได้ {thai_date(date.fromisoformat(hv['next']))} (อีก {hv['daysLeft']} วัน)"
                                           if hv.get("next") else "ยังคาดการณ์ไม่ได้")) + "\n" + "\n".join(hv["basis"]))
            else:
                line_reply(token, status_text() + "\n\nพิมพ์ \"วิเคราะห์\" \"เก็บเกี่ยว\" หรือส่งรูปโรงเรือนมาได้ครับ")
    return jsonify(ok=True)
