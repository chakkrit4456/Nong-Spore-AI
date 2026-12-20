#!/usr/bin/env bash
# =============================================================
#  Nong Spore AI - เปลี่ยนรหัสผ่านผู้ดูแลระบบ (ตั้งรหัสใหม่เอง)
#  ต้องรันเป็น root บนเซิร์ฟเวอร์ (ไม่ต้องใช้ sudo)
#
#  ใช้:  nong-spore-change-password              เปลี่ยนรหัสของ admin (พิมพ์รหัสใหม่ 2 ครั้ง)
#        nong-spore-change-password somchai      เปลี่ยนรหัสของผู้ใช้ somchai
#        nong-spore-change-password admin --random   สุ่มรหัสใหม่ให้และแสดงบนจอ
#  ถ้ายังไม่มีผู้ใช้ชื่อนี้ ระบบจะสร้างให้
#  (หรือรันจากโฟลเดอร์โปรเจค: bash change-admin-password.sh)
# =============================================================
set -euo pipefail
APP=nong-spore-ai
APP_DIR=/opt/$APP
ENV_FILE=/etc/$APP.env
CRED_FILE=/root/$APP-credentials.txt
MIN_PASS=8

die(){ printf '\033[31m[ERROR]\033[0m %s\n' "$*" >&2; exit 1; }
[[ $EUID -eq 0 ]] || die "กรุณาล็อกอินเป็น root แล้วรันใหม่"
[[ -f "$ENV_FILE" && -f "$APP_DIR/app.py" ]] || die "ยังไม่ได้ติดตั้ง Nong Spore AI (รัน install.sh ก่อน)"

USER_NAME=${1:-admin}
[[ "$USER_NAME" =~ ^[A-Za-z0-9_.-]{3,32}$ ]] || die "ชื่อผู้ใช้ต้องมี 3-32 ตัว ใช้ได้เฉพาะ A-Z a-z 0-9 _ . -"

if [[ "${2:-}" == "--random" ]]; then
  NEW_PASS=$(tr -dc 'A-Za-z0-9' </dev/urandom | head -c 16 || true)
else
  [[ -t 0 ]] || die "ต้องรันในหน้าจอ terminal เพื่อพิมพ์รหัสผ่าน (หรือใช้ --random)"
  echo "เปลี่ยนรหัสผ่านของผู้ใช้: $USER_NAME"
  read -rsp "รหัสผ่านใหม่ (อย่างน้อย $MIN_PASS ตัว): " NEW_PASS; echo
  (( ${#NEW_PASS} >= MIN_PASS )) || die "รหัสผ่านต้องยาวอย่างน้อย $MIN_PASS ตัวอักษร"
  read -rsp "พิมพ์รหัสผ่านใหม่อีกครั้ง: " P2; echo
  [[ "$NEW_PASS" == "$P2" ]] || die "รหัสผ่านทั้งสองครั้งไม่ตรงกัน ยังไม่ได้เปลี่ยน"
fi

( set -a; . "$ENV_FILE"; set +a; cd "$APP_DIR" && NSA_USER="$USER_NAME" NSA_PASS="$NEW_PASS" python3 app.py --set-password >/dev/null )

# ไฟล์สรุปการติดตั้งเก็บรหัสที่สุ่มตอนติดตั้งไว้ อัปเดตให้ไม่แสดงรหัสเก่าที่ใช้ไม่ได้แล้ว
if [[ -f "$CRED_FILE" ]] && grep -q "ผู้ใช้หน้าเว็บ.*: $USER_NAME\$" "$CRED_FILE"; then
  if [[ "${2:-}" == "--random" ]]; then
    sed -i "s|^\(รหัสผ่านหน้าเว็บ *: \).*|\1$NEW_PASS|" "$CRED_FILE"
  else
    sed -i "s|^\(รหัสผ่านหน้าเว็บ *: \).*|\1(เปลี่ยนเองเมื่อ $(date '+%F %T'))|" "$CRED_FILE"
  fi
fi

echo "--------------------------------------------"
echo "เปลี่ยนรหัสผ่านของ $USER_NAME เรียบร้อย"
[[ "${2:-}" == "--random" ]] && echo "รหัสผ่านใหม่: $NEW_PASS"
echo "เข้าสู่ระบบหน้าเว็บด้วยรหัสผ่านใหม่ได้ทันที"
echo "--------------------------------------------"
