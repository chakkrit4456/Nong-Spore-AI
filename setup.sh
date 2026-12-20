#!/usr/bin/env bash
# =============================================================
#  Nong Spore AI - ติดตั้ง/อัปเดตคำสั่งเดียวจบ บน Debian 13 (รันเป็น root ไม่ต้องใช้ sudo)
#
#     curl -fsSL https://raw.githubusercontent.com/chakkrit4456/Nong-Spore-AI/main/setup.sh | bash
#
#  ใช้กับเฟิร์มแวร์ spore.ino ได้ทันทีโดยไม่ต้องแก้ไฟล์ .ino:
#   - บอร์ดส่งข้อมูลไป https://nong-spore.onrender.com/api/ingest (เขียนตายตัวในไฟล์)
#     สคริปต์นี้ตั้ง DNS (dnsmasq) บนเครื่องนี้ให้ชื่อนั้นชี้มาที่เครื่องนี้แทน
#   - บอร์ดใช้ token "YOUR_DEVICE_TOKEN" เซิร์ฟเวอร์จะรับ token นี้เฉพาะบอร์ดในวง LAN
#     (คนจากอินเทอร์เน็ตที่เข้ามาทาง Cloudflare ใช้ token นี้ไม่ได้)
#   - หน้าเว็บเปิดได้ที่ https://nong-spore.itdev.in.th ผ่าน Cloudflare Tunnel (ไม่วน redirect)
#  สิ่งเดียวที่ต้องทำเอง: ตั้ง DNS ของเราเตอร์ Wi-Fi ที่บอร์ดใช้ ให้เป็น IP ของเครื่องนี้
#
#  เปลี่ยนค่าได้ เช่น
#     curl -fsSL .../setup.sh | DOMAIN=example.com ADMIN_PASSWORD='รหัสใหม่' bash
#  รันซ้ำเมื่อไรก็ได้ เพื่ออัปเดตเป็นเวอร์ชันล่าสุด (หรือใช้คำสั่ง nong-spore-update)
# =============================================================
set -euo pipefail

main() {
  local REPO=${REPO:-https://github.com/chakkrit4456/Nong-Spore-AI.git}
  local BRANCH=${BRANCH:-main}
  local SRC=/opt/nong-spore-ai-src

  [[ $EUID -eq 0 ]] || { echo "กรุณาล็อกอินเป็น root แล้วรันใหม่ (เช่น su - )" >&2; exit 1; }

  printf '\n\033[36m==> ดาวน์โหลดโค้ดล่าสุด\033[0m\n'
  export DEBIAN_FRONTEND=noninteractive
  command -v git >/dev/null || { apt-get update -q && apt-get install -y -q git ca-certificates curl; }
  if [[ -d "$SRC/.git" ]]; then
    git -C "$SRC" fetch -q origin "$BRANCH"
    git -C "$SRC" reset -q --hard "origin/$BRANCH"
  else
    rm -rf "$SRC"
    git clone -q --branch "$BRANCH" "$REPO" "$SRC"
  fi
  echo "เวอร์ชัน: $(git -C "$SRC" log -1 --format='%h %s')"
  install -m 755 "$SRC/setup.sh" /usr/local/sbin/nong-spore-update

  DOMAIN=${DOMAIN:-nong-spore.itdev.in.th} \
  LAN_DNS=${LAN_DNS:-1} \
  LAN_DNS_NAMES=${LAN_DNS_NAMES:-nong-spore.onrender.com} \
  LAN_DEVICE_TOKEN=${LAN_DEVICE_TOKEN:-YOUR_DEVICE_TOKEN} \
    bash "$SRC/install.sh"

  local IP; IP=$(hostname -I | awk '{print $1}')
  cat <<EOF

################################################################
  ขั้นตอนสุดท้าย (ทำครั้งเดียว ที่เราเตอร์ Wi-Fi "Nongspore101" ที่บอร์ดใช้)
  ตั้ง DNS ของ DHCP (Primary DNS) = $IP
  แล้วรีสตาร์ทบอร์ด ESP32 (ถอดปลั๊กแล้วเสียบใหม่)

  เงื่อนไขที่ spore.ino ต้องการ (ไม่ต้องแก้ไฟล์):
   - Wi-Fi ชื่อและรหัสตามที่เขียนใน spore.ino (2.4 GHz)
   - Wi-Fi นี้ต้องอยู่วงเดียวกับเซิร์ฟเวอร์ ($IP) ไม่ใช่ฮอตสปอตมือถือ

  ตรวจว่าใช้ได้: จอ LCD ขึ้น W:OK, Serial Monitor ขึ้น HTTP Code: 200
  และหน้าเว็บ https://${DOMAIN:-nong-spore.itdev.in.th} ขึ้น "บอร์ดออนไลน์"
  อัปเดตครั้งต่อไป: nong-spore-update
################################################################
EOF
}

main "$@"
