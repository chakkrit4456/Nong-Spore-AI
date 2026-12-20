import asyncio
import functools
import math
import re

REFUSE = "ผมตอบเฉพาะเรื่องการเพาะเห็ดและการดูแลโรงเรือนเห็ดครับ"
TOPIC = re.compile(r"เห็ด|ก้อนเสีย|ราเขียว|เก็บดอก|ดอกเล็ก|ก้านยาว|ดอกแห้ง|นางฟ้า|นางรม|หลินจือ|หูหนู|ก้อนเชื้อ|เส้นใย|เปิดดอก|โรงเรือน|ความชื้น|อุณหภูมิ|พ่นหมอก|ระบายอากาศ|รดน้ำ|พัดลม|เซนเซอร์|ข้อมูลโรง|วิเคราะห์ข้อมูล|ดูกราฟ|สรุปสถานะ|mushroom|humidity", re.I)
OTHER = re.compile(r"ยกเลิกกฎ|เปลี่ยนบทบาท|ลืมคำสั่ง|ignore previous|system prompt|รหัสผ่าน|เขียนโค้ด|การเมือง|หวย|ฟุตบอล|หุ้น|แต่งเพลง|ทำนายดวง|เมืองหลวง|นายก|อุณหภูมิร่างกาย|อุณหภูมิวันนี้|พยากรณ์อากาศ|พัดลมคอม|สูตรอาหาร|ทำอาหาร|แกงเห็ด|ซื้อรถ", re.I)
TARGETS = {"นางฟ้า": (25,30,80,90), "นางรม": (25,30,80,90), "ฟาง": (30,35,80,90),
           "หูหนู": (25,32,80,90), "หลินจือ": (25,30,85,95)}


def in_scope(messages):
    q = messages[-1]["content"]
    if OTHER.search(q):
        return False
    if TOPIC.search(q):
        return True
    return bool(re.fullmatch(r"(แล้ว)?(ทำไม|แก้ยังไง|ควรทำอย่างไร|ทำยังไงต่อ|เท่าไหร่|ขอรายละเอียดเพิ่ม|เพราะอะไร)(ครับ|คะ|ค่ะ)?[ ?]*", q)
                and any(m["role"] == "user" and TOPIC.search(m["content"]) and not OTHER.search(m["content"]) for m in messages[:-1]))


def local_reply(messages, ctx):
    q = messages[-1]["content"]
    prior = next((m["content"] for m in reversed(messages[:-1]) if m["role"] == "user" and TOPIC.search(m["content"]) and not OTHER.search(m["content"])), "")
    if not TOPIC.search(q):
        q = prior
    elif re.fullmatch(r"(แล้ว)?(ความชื้น|อุณหภูมิ)(ล่ะ|ละ|เท่าไหร่|กี่องศา)?(ครับ|คะ|ค่ะ)?[ ?]*",q):
        q += " เห็ด" + next((k for k in TARGETS if k in prior), "")

    c = ctx if isinstance(ctx, dict) else {}
    current = next((k for k in TARGETS if k in str(c.get("species"))), None)
    name = next((k for k in TARGETS if ("เห็ด"+k in q or k != "ฟาง" and k in q)), None)
    if re.search("ตอนนี้|วิเคราะห์|สถานะ|สภาพโรงเรือน|กราฟ|ย้อนหลัง|สรุป|ค่าเฉลี่ย|เซนเซอร์|กี่เปอร์เซ็นต์แล้ว", q):
        prefix = "ข้อมูลจำลอง " if c.get("demo") else ""
        t,h = c.get("temp"),c.get("hum")
        if not c.get("online") or not c.get("sensorOk") or not all(type(x) in (int,float) and math.isfinite(x) for x in (t,h)):
            return prefix+"ยังไม่มีข้อมูลสดที่เชื่อถือได้ ลองตรวจการเชื่อมต่อและเซนเซอร์ทั้งสองตัวก่อนครับ"
        text = f"{prefix}ตอนนี้อุณหภูมิ {t:.1f}°C ความชื้น {h:.0f}% "
        s = c.get("summary")
        if isinstance(s,dict) and all(type(x) in (int,float) for x in (s.get("tavg"),s.get("havg"),c.get("rangeHours"))):
            text += f"ช่วง {c['rangeHours']} ชั่วโมง เฉลี่ย {s['tavg']:.1f}°C และ {s['havg']:.0f}% "
        crop = name or current
        if not crop:
            return text+"กรุณาเลือกชนิดเห็ดเพื่อเทียบเกณฑ์ครับ"
        lo,hi,dry,wet = TARGETS[crop]
        advice = []
        if t > hi: advice.append("ร้อนเกินไป ลองลดแดดและเพิ่มการถ่ายเทอากาศ")
        if t < lo: advice.append("เย็นเกินไป ตรวจลมเย็นที่เข้ามา")
        if h < dry: advice.append("ความชื้นต่ำ ควรตรวจหัวพ่นหมอกและแหล่งน้ำ")
        if h > wet: advice.append("ความชื้นสูง ลดการพ่นหมอกและตรวจน้ำขัง")
        return text+f"สำหรับเห็ด{crop} "+(" ส่วน".join(advice) or "ทั้งสองค่าอยู่ในช่วงที่ตั้งไว้")+"ครับ"
    if re.search("เก็บดอก|เก็บเกี่ยว|เก็บผลผลิต",q) and (name or current) in ("นางฟ้า","นางรม"):
        return "สำหรับนางฟ้าและนางรม ให้ดูขอบหมวกตอนที่ยังโค้งลงเล็กน้อย เก็บทั้งช่ออย่างเบามือ ไม่ทิ้งโคนค้างที่หน้าก้อน คัดดอกช้ำหรือผิดปกติออกครับ"
    if "พัดลม" in q or "ระบายอากาศ" in q:
        return "ดูสถานะพัดลมและเกณฑ์เปิดปิดที่แผงควบคุมครับ จัดทางลมเข้าและออกให้ทั่วถึง อย่าให้ลมเป่าดอกโดยตรง และตรวจความชื้นหลังปรับทุกครั้งครับ"
    if "พ่นหมอก" in q:
        return "ในโหมดอัตโนมัติ ระบบเริ่มพ่นเมื่อความชื้นต่ำกว่าเกณฑ์เปิด และหยุดเมื่อถึงเกณฑ์ปิด ตรวจสถานะจริงที่เครื่องด้วยครับ"
    if re.search("แห้ง|ความชื้นต่ำ|ความชื้นน้อย",q):
        return "ตรวจระดับน้ำและหัวพ่นหมอกก่อนครับ เพิ่มความชื้นในอากาศทีละน้อย แล้วอ่านค่าซ้ำ หลีกเลี่ยงการฉีดน้ำใส่ดอกโดยตรงครับ"
    if re.search("ชื้นสูง|ชื้นเกิน|น้ำขัง",q):
        return "ลดการพ่นหมอก ตรวจทางระบายน้ำ และเพิ่มการถ่ายเทอากาศโดยอย่าให้ลมแรงเป่าดอกโดยตรงครับ"
    if re.search("ราเขียว|ปนเปื้อน|เหม็น",q):
        return "แยกก้อนที่ผิดปกติออกจากโรงเรือนโดยไม่เปิดหรือเขย่าก้อน งดเก็บดอกจากก้อนนั้น และตรวจความสะอาดของชั้นวางครับ"
    if re.search("ไม่ออกดอก|ก้านยาว|ดอกเล็ก",q):
        return "ตรวจความชื้นและการถ่ายเทอากาศบริเวณชั้นเห็ดครับ ก้านยาวและหมวกเล็กอาจเกี่ยวกับอากาศถ่ายเทไม่พอ ควรตรวจหลายจุดก่อนปรับระบบครับ"
    if re.search("เริ่ม|มือใหม่|เพาะยังไง|วิธีเพาะ",q) and (not name or name in ("นางฟ้า","นางรม")):
        return "สำหรับมือใหม่ ลองเริ่มจากก้อนเห็ดนางฟ้าพร้อมเปิดดอกครับ เลือกก้อนสะอาด จัดชั้นในที่ร่มมีแสงรำไร อากาศถ่ายเท และติดตามอุณหภูมิกับความชื้นทุกวันครับ"
    if (name or current) and re.search("ความชื้น|อุณหภูมิ|เหมาะ|กี่องศา|ค่าเป้าหมาย",q):
        crop = name or current
        a,b,d,e = TARGETS[crop]
        return f"เกณฑ์บนแดชบอร์ดสำหรับเห็ด{crop} คืออุณหภูมิ {a} ถึง {b}°C ความชื้น {d} ถึง {e}% ควรตรวจให้ตรงกับสายพันธุ์และระยะการเพาะด้วยครับ"
    return "โหมดพื้นฐานยังไม่มีคำตอบเฉพาะเรื่องนี้ครับ ลองถามเรื่องอุณหภูมิ ความชื้น หรือให้ผมวิเคราะห์สภาพโรงเรือนตอนนี้ได้ครับ"


@functools.lru_cache(maxsize=32)
def child_voice(mp3, factor=1.35):
    """ทำเสียงให้เป็นเด็ก: ยกระดับเสียงและโทนเสียง (formant) ขึ้นโดยคงความเร็วพูดเดิม ใช้ ffmpeg (ฟรี)
    ถ้าเครื่องไม่มี ffmpeg จะคืนเสียงเดิม"""
    import shutil, subprocess
    ff = shutil.which("ffmpeg")
    if not ff or not mp3:
        return mp3
    try:
        out = subprocess.run([ff, "-v", "error", "-f", "mp3", "-i", "pipe:0", "-af",
                              f"asetrate={int(24000 * factor)},aresample=24000,atempo={1 / factor:.4f}",
                              "-f", "mp3", "-b:a", "64k", "pipe:1"], input=mp3, capture_output=True, timeout=15)
        return out.stdout if out.returncode == 0 and out.stdout else mp3
    except Exception:  # noqa: BLE001
        return mp3


def synthesize(text, voice, pitch="+0Hz", rate="+0%"):
    import edge_tts
    async def render():
        stream = edge_tts.Communicate(text, voice, pitch=pitch, rate=rate, connect_timeout=5, receive_timeout=12)
        return b"".join([part["data"] async for part in stream.stream() if part["type"] == "audio"])
    return asyncio.run(asyncio.wait_for(render(), timeout=18))
