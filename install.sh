#!/usr/bin/env bash
# =============================================================
#  Nong Spore AI - ติดตั้งบน Debian 13 (trixie) แบบ standard
#  ติดตั้ง: MariaDB + Flask/Gunicorn + Nginx (HTTP + HTTPS)
#  ใช้ได้กับเฟิร์มแวร์ spore.ino (DHT11 x2 + พัดลม + เครื่องพ่นหมอก)
#
#  วิธีใช้ (ล็อกอินเป็น root บนเซิร์ฟเวอร์ ไม่ต้องใช้ sudo):
#     git clone https://github.com/chakkrit4456/Nong-Spore-AI.git
#     cd Nong-Spore-AI
#     bash install.sh
#
#  ตัวเลือก (ใส่หน้าคำสั่ง เช่น  DEVICE_TOKEN=YOUR_DEVICE_TOKEN bash install.sh):
#     DOMAIN=example.com        ชื่อโดเมน (ค่าเริ่มต้น _ = รับทุกชื่อ/IP)
#                               ใช้ Cloudflare Tunnel: DOMAIN=nong-spore.itdev.in.th และตั้ง
#                               Service URL ใน Cloudflare เป็น http://<IP เครื่องนี้>:80
#     LE_EMAIL=me@example.com   ใส่คู่กับ DOMAIN เพื่อขอใบรับรอง Let's Encrypt จริง
#     HTTP_PORT=80              พอร์ต HTTP
#     HTTPS_PORT=443            พอร์ต HTTPS (spore.ino ส่งข้อมูลผ่าน HTTPS)
#     DEVICE_TOKEN=...          token ของบอร์ด ต้องตรงกับ DEVICE_TOKEN ใน spore.ino
#                               (ไม่ใส่ = สุ่มให้ แล้วนำไปใส่ในเฟิร์มแวร์)
#     LAN_DNS=1                 ใช้กับ spore.ino แบบไม่แก้ไฟล์: ติดตั้ง DNS (dnsmasq) ให้ชื่อใน
#                               LAN_DNS_NAMES (ค่าเริ่มต้น nong-spore.onrender.com) ชี้มาที่เครื่องนี้
#                               แล้วตั้ง DNS ของเราเตอร์ Wi-Fi ที่บอร์ดใช้ให้เป็น IP ของเครื่องนี้
#     LAN_DEVICE_TOKEN=...      token ที่รับเฉพาะบอร์ดในวง LAN (ไม่รับจากอินเทอร์เน็ต/Cloudflare)
#                               ใช้กับค่าตัวอย่างใน spore.ino เช่น YOUR_DEVICE_TOKEN
#  ติดตั้งแบบคำสั่งเดียวสำหรับ spore.ino ที่ไม่แก้ไฟล์: ดู setup.sh
#     ADMIN_USER=admin          ชื่อผู้ดูแลคนแรก (สร้างเฉพาะตอนยังไม่มีผู้ใช้)
#     ADMIN_PASSWORD=...        ตั้ง/เปลี่ยนรหัสผ่านของ ADMIN_USER เป็นค่านี้ (อย่างน้อย 8 ตัว)
#  เปลี่ยนรหัสผ่าน admin ภายหลัง: nong-spore-change-password
#     OPENROUTER_API_KEY=...    เปิดใช้ผู้ช่วย AI "น้องสปอร์" และการวิเคราะห์ภาพโรงเรือน (ไม่ใส่ก็ได้)
#     LINE_CHANNEL_TOKEN=...    LINE OA: Channel access token (ตั้งในหน้าเว็บแทนได้)
#     LINE_CHANNEL_SECRET=...   LINE OA: Channel secret (ตั้งในหน้าเว็บแทนได้)
#  รันซ้ำได้ (ใช้อัปเดตเวอร์ชันด้วย): รหัสผ่าน token และใบรับรองเดิมจะถูกเก็บไว้
# =============================================================
set -euo pipefail

APP=nong-spore-ai
APP_DIR=/opt/$APP
ENV_FILE=/etc/$APP.env
CRED_FILE=/root/$APP-credentials.txt
SSL_DIR=/etc/ssl/$APP
SVC_USER=nongspore
DOMAIN=${DOMAIN:-_}
LE_EMAIL=${LE_EMAIL:-}
HTTP_PORT=${HTTP_PORT:-80}
HTTPS_PORT=${HTTPS_PORT:-443}
ADMIN_USER=${ADMIN_USER:-admin}
CHARTJS_URL="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ค่าที่ผู้ใช้ส่งมาทางคำสั่ง มีผลเหนือค่าเดิมใน $ENV_FILE
ARG_DEVICE_TOKEN=${DEVICE_TOKEN:-}
ARG_ADMIN_PASSWORD=${ADMIN_PASSWORD:-}
[[ -z "$ARG_ADMIN_PASSWORD" || ${#ARG_ADMIN_PASSWORD} -ge 8 ]] || { echo "ADMIN_PASSWORD ต้องยาวอย่างน้อย 8 ตัว" >&2; exit 1; }
ARG_OPENROUTER_API_KEY=${OPENROUTER_API_KEY:-}
ARG_OPENROUTER_MODEL=${OPENROUTER_MODEL:-}
ARG_LINE_CHANNEL_TOKEN=${LINE_CHANNEL_TOKEN:-}
ARG_LINE_CHANNEL_SECRET=${LINE_CHANNEL_SECRET:-}
ARG_LAN_DNS=${LAN_DNS:-}
ARG_LAN_DNS_NAMES=${LAN_DNS_NAMES:-}
ARG_LAN_DEVICE_TOKEN=${LAN_DEVICE_TOKEN:-}

c_ok(){ printf '\033[32m[OK]\033[0m %s\n' "$*"; }
c_step(){ printf '\n\033[36m==> %s\033[0m\n' "$*"; }
c_warn(){ printf '\033[33m[!]\033[0m %s\n' "$*"; }
die(){ printf '\033[31m[ERROR]\033[0m %s\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "กรุณาล็อกอินเป็น root แล้วรันใหม่ (เช่น su - แล้ว bash install.sh)"
[[ -f "$SRC/server/app.py" ]] || die "ไม่พบ server/app.py ให้รันสคริปต์จากโฟลเดอร์โปรเจค"
. /etc/os-release
[[ "${ID:-}" == "debian" ]] || c_warn "สคริปต์นี้ทดสอบกับ Debian เท่านั้น (พบ ${PRETTY_NAME:-unknown})"
[[ "${VERSION_ID:-}" == "13" ]] || c_warn "ออกแบบสำหรับ Debian 13 (พบ ${PRETTY_NAME:-unknown}) จะลองติดตั้งต่อ"

rand(){ tr -dc 'A-Za-z0-9' </dev/urandom | head -c "$1" || true; }

# ---------- 1. แพ็กเกจ ----------
c_step "ติดตั้งแพ็กเกจ"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q mariadb-server python3 python3-flask python3-pymysql python3-cryptography \
  python3-venv gunicorn nginx openssl curl ca-certificates ffmpeg
systemctl enable --now mariadb
c_ok "ติดตั้งแพ็กเกจแล้ว"

# ---------- 2. รหัสผ่าน / token ----------
c_step "เตรียมค่าความลับ"
if [[ -f "$ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  c_ok "ใช้ค่าเดิมจาก $ENV_FILE"
fi
[[ -n "$ARG_DEVICE_TOKEN" ]] && DEVICE_TOKEN=$ARG_DEVICE_TOKEN
[[ -n "$ARG_OPENROUTER_API_KEY" ]] && OPENROUTER_API_KEY=$ARG_OPENROUTER_API_KEY
[[ -n "$ARG_OPENROUTER_MODEL" ]] && OPENROUTER_MODEL=$ARG_OPENROUTER_MODEL
[[ -n "$ARG_LINE_CHANNEL_TOKEN" ]] && LINE_CHANNEL_TOKEN=$ARG_LINE_CHANNEL_TOKEN
[[ -n "$ARG_LINE_CHANNEL_SECRET" ]] && LINE_CHANNEL_SECRET=$ARG_LINE_CHANNEL_SECRET
[[ -n "$ARG_LAN_DNS" ]] && LAN_DNS=$ARG_LAN_DNS
[[ -n "$ARG_LAN_DNS_NAMES" ]] && LAN_DNS_NAMES=$ARG_LAN_DNS_NAMES
[[ -n "$ARG_LAN_DEVICE_TOKEN" ]] && LAN_DEVICE_TOKEN=$ARG_LAN_DEVICE_TOKEN
LAN_DNS=${LAN_DNS:-0}
LAN_DNS_NAMES=${LAN_DNS_NAMES:-nong-spore.onrender.com}
LAN_DEVICE_TOKEN=${LAN_DEVICE_TOKEN:-}
# token หลักใช้ได้จากทุกที่ ห้ามซ้ำกับ token ที่จำกัดให้ใช้เฉพาะ LAN
[[ -n "$LAN_DEVICE_TOKEN" && "${DEVICE_TOKEN:-}" == "$LAN_DEVICE_TOKEN" ]] && DEVICE_TOKEN=""
DB_NAME=${DB_NAME:-nong_spore_ai}
DB_USER=${DB_USER:-nongspore}
DB_PASS=${DB_PASS:-$(rand 32)}
DEVICE_TOKEN=${DEVICE_TOKEN:-$(rand 40)}
RETENTION_DAYS=${RETENTION_DAYS:-180}
SECRET_KEY=${SECRET_KEY:-$(rand 64)}
OPENROUTER_API_KEY=${OPENROUTER_API_KEY:-}
OPENROUTER_MODEL=${OPENROUTER_MODEL:-anthropic/claude-haiku-5.5}
LINE_CHANNEL_TOKEN=${LINE_CHANNEL_TOKEN:-}
LINE_CHANNEL_SECRET=${LINE_CHANNEL_SECRET:-}
PHOTO_DIR=/var/lib/$APP/photos
if [[ "$DOMAIN" != "_" ]]; then PUBLIC_URL=${PUBLIC_URL:-https://$DOMAIN}; else PUBLIC_URL=${PUBLIC_URL:-}; fi
NEW_ADMIN_PASS=""
[[ "$DEVICE_TOKEN" == "YOUR_DEVICE_TOKEN" ]] && \
  c_warn "DEVICE_TOKEN เป็นค่าตัวอย่างของ spore.ino ใครก็เดาได้ ควรเปลี่ยนเป็นค่าสุ่มทั้งในเฟิร์มแวร์และเซิร์ฟเวอร์"

id -u "$SVC_USER" >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin "$SVC_USER"

umask 077
cat >"$ENV_FILE" <<EOF
DB_HOST=localhost
DB_NAME=$DB_NAME
DB_USER=$DB_USER
DB_PASS=$DB_PASS
DB_TZ=+07:00
DEVICE_TOKEN=$DEVICE_TOKEN
RETENTION_DAYS=$RETENTION_DAYS
SECRET_KEY=$SECRET_KEY
OPENROUTER_API_KEY=$OPENROUTER_API_KEY
OPENROUTER_MODEL=$OPENROUTER_MODEL
LAN_DEVICE_TOKEN=$LAN_DEVICE_TOKEN
LAN_DNS=$LAN_DNS
LAN_DNS_NAMES="$LAN_DNS_NAMES"
LINE_CHANNEL_TOKEN=$LINE_CHANNEL_TOKEN
LINE_CHANNEL_SECRET=$LINE_CHANNEL_SECRET
PUBLIC_URL=$PUBLIC_URL
PHOTO_DIR=$PHOTO_DIR
APP_TZ=Asia/Bangkok
EOF
chown root:"$SVC_USER" "$ENV_FILE"; chmod 640 "$ENV_FILE"
umask 022

# ---------- 3. ฐานข้อมูล ----------
c_step "สร้างฐานข้อมูล MariaDB"
mariadb <<SQL
CREATE DATABASE IF NOT EXISTS \`$DB_NAME\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS '$DB_USER'@'localhost' IDENTIFIED BY '$DB_PASS';
ALTER USER '$DB_USER'@'localhost' IDENTIFIED BY '$DB_PASS';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$DB_USER'@'localhost';
FLUSH PRIVILEGES;
SQL
c_ok "ฐานข้อมูล $DB_NAME พร้อม"

# ---------- 4. ไฟล์แอป ----------
c_step "คัดลอกไฟล์แอปไปที่ $APP_DIR"
mkdir -p "$APP_DIR/static/vendor"
rm -rf "$APP_DIR/static/img"   # แกลเลอรีรูปถูกถอดออกจากหน้าเว็บแล้ว
cp "$SRC/server/app.py" "$SRC/server/spore.py" "$SRC/server/farm.py" "$APP_DIR/"
python3 -m venv --system-site-packages "$APP_DIR/venv"
"$APP_DIR/venv/bin/python" -m pip install 'edge-tts>=7.2,<8'
cp -r "$SRC/server/static/." "$APP_DIR/static/"
if [[ ! -s "$APP_DIR/static/vendor/chart.umd.min.js" ]]; then
  curl -fsSL "$CHARTJS_URL" -o "$APP_DIR/static/vendor/chart.umd.min.js" \
    || die "ดาวน์โหลด Chart.js ไม่สำเร็จ ตรวจอินเทอร์เน็ตของเซิร์ฟเวอร์"
fi
chown -R root:root "$APP_DIR"; chmod -R a+rX "$APP_DIR"
c_ok "คัดลอกไฟล์แล้ว"

c_step "สร้าง/อัปเดตตารางในฐานข้อมูล"
( set -a; . "$ENV_FILE"; set +a; cd "$APP_DIR" && python3 app.py --init-db )
install -m 755 "$SRC/reset-admin-password.sh" /usr/local/sbin/nong-spore-reset-password
install -m 755 "$SRC/change-admin-password.sh" /usr/local/sbin/nong-spore-change-password
USERS=$( set -a; . "$ENV_FILE"; set +a; cd "$APP_DIR" && python3 app.py --count-users )
if [[ -n "$ARG_ADMIN_PASSWORD" ]]; then
  ( set -a; . "$ENV_FILE"; set +a; cd "$APP_DIR" && NSA_USER="$ADMIN_USER" NSA_PASS="$ARG_ADMIN_PASSWORD" python3 app.py --set-password >/dev/null )
  NEW_ADMIN_PASS="(ตั้งจาก ADMIN_PASSWORD เมื่อ $(date '+%F %T'))"
  c_ok "ตั้งรหัสผ่านของ $ADMIN_USER ตาม ADMIN_PASSWORD แล้ว"
elif [[ "$USERS" == "0" ]]; then
  NEW_ADMIN_PASS=$(rand 16)
  ( set -a; . "$ENV_FILE"; set +a; cd "$APP_DIR" && NSA_USER="$ADMIN_USER" NSA_PASS="$NEW_ADMIN_PASS" python3 app.py --set-password >/dev/null )
  c_ok "สร้างผู้ดูแลระบบ $ADMIN_USER แล้ว"
else
  c_ok "มีผู้ใช้อยู่แล้ว $USERS คน (ไม่สร้างใหม่)"
fi

# ---------- 5. systemd ----------
c_step "ตั้งค่า systemd service"
cat >/etc/systemd/system/$APP.service <<EOF
[Unit]
Description=Nong Spore AI dashboard
After=network.target mariadb.service
Requires=mariadb.service

[Service]
User=$SVC_USER
Group=$SVC_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$APP_DIR/venv/bin/python -m gunicorn --workers 3 --timeout 150 --bind 127.0.0.1:8000 --access-logfile - app:app
Restart=always
RestartSec=3
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
StateDirectory=$APP
ReadWritePaths=/var/lib/$APP

[Install]
WantedBy=multi-user.target
EOF
# service แจ้งเตือน LINE: ตรวจกฎ ตารางรดน้ำ/ระบายอากาศ/เก็บเกี่ยว และสรุปประจำวัน ทุก 30 วินาที
cat >/etc/systemd/system/$APP-notifier.service <<EOF
[Unit]
Description=Nong Spore AI LINE notifier
After=network-online.target mariadb.service $APP.service
Wants=network-online.target
Requires=mariadb.service

[Service]
User=$SVC_USER
Group=$SVC_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
Environment=PYTHONUNBUFFERED=1
ExecStart=$APP_DIR/venv/bin/python app.py --notifier
Restart=always
RestartSec=10
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
StateDirectory=$APP
ReadWritePaths=/var/lib/$APP

[Install]
WantedBy=multi-user.target
EOF
install -d -o "$SVC_USER" -g "$SVC_USER" -m 750 /var/lib/$APP "$PHOTO_DIR"
systemctl daemon-reload
systemctl enable $APP $APP-notifier >/dev/null
systemctl restart $APP $APP-notifier
c_ok "service $APP และ $APP-notifier ทำงานแล้ว"

# ---------- 6. ใบรับรอง HTTPS ----------
# spore.ino ใช้ WiFiClientSecure + setInsecure() จึงต้องส่งผ่าน HTTPS แต่ยอมรับใบรับรองที่เซ็นเอง
c_step "เตรียมใบรับรอง HTTPS"
IP=$(hostname -I | awk '{print $1}')
mkdir -p "$SSL_DIR"; chmod 700 "$SSL_DIR"
if [[ ! -s "$SSL_DIR/cert.pem" || ! -s "$SSL_DIR/key.pem" ]]; then
  SAN="IP:${IP:-127.0.0.1},IP:127.0.0.1,DNS:localhost"
  [[ "$DOMAIN" != "_" ]] && SAN="DNS:$DOMAIN,$SAN"
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
    -keyout "$SSL_DIR/key.pem" -out "$SSL_DIR/cert.pem" \
    -subj "/CN=${DOMAIN/#_/$IP}" -addext "subjectAltName=$SAN" 2>/dev/null
  chmod 600 "$SSL_DIR/key.pem"
  c_ok "สร้างใบรับรองแบบเซ็นเอง (อายุ 10 ปี) ที่ $SSL_DIR"
else
  c_ok "ใช้ใบรับรองเดิมที่ $SSL_DIR"
fi

# ---------- 7. nginx ----------
LAN_NAMES_NGINX=$([[ "$LAN_DNS" == "1" ]] && echo "$LAN_DNS_NAMES" || true)
c_step "ตั้งค่า Nginx"
rm -f /etc/nginx/$APP.htpasswd   # เวอร์ชันเก่าใช้ basic auth ตอนนี้แอปจัดการการเข้าสู่ระบบเอง

PROXY='
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $ns_proto;
        proxy_read_timeout 150s;'

cat >/etc/nginx/sites-available/$APP <<EOF
# มาผ่าน Cloudflare Tunnel / reverse proxy ที่ทำ HTTPS ให้แล้ว (มี X-Forwarded-Proto: https
# หรือ CF-Connecting-IP) -> ห้าม redirect ไป https อีก ไม่เช่นนั้นจะวนไม่รู้จบ (ERR_TOO_MANY_REDIRECTS)
map "\$http_x_forwarded_proto|\$http_cf_connecting_ip" \$ns_redirect_https {
    default        0;
    "~^(http)?\|\$" 1;
}
map \$http_x_forwarded_proto \$ns_proto {
    default \$http_x_forwarded_proto;
    ""      \$scheme;
}

# HTTP: เข้าตรงด้วย IP จะถูกพาไป HTTPS ส่วนที่มาผ่าน Cloudflare Tunnel จะแสดงหน้าเว็บเลย
server {
    listen $HTTP_PORT;
    listen [::]:$HTTP_PORT;
    server_name $DOMAIN $LAN_NAMES_NGINX;
    client_max_body_size 12m;

    location = /api/ingest {$PROXY
    }
    location = /healthz {$PROXY
    }
    location /.well-known/acme-challenge/ {
        root /var/www/html;
    }
    location / {
        if (\$ns_redirect_https) {
            return 301 https://\$host$([[ "$HTTPS_PORT" == "443" ]] || echo ":$HTTPS_PORT")\$request_uri;
        }$PROXY
    }
}

# HTTPS: หน้าเว็บ + spore.ino ส่งข้อมูลมาที่ /api/ingest
server {
    listen $HTTPS_PORT ssl;
    listen [::]:$HTTPS_PORT ssl;
    http2 on;
    server_name $DOMAIN $LAN_NAMES_NGINX;
    client_max_body_size 12m;

    ssl_certificate     $SSL_DIR/cert.pem;
    ssl_certificate_key $SSL_DIR/key.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_session_cache shared:nongspore:1m;

    add_header X-Content-Type-Options nosniff;
    add_header X-Frame-Options SAMEORIGIN;

    location / {$PROXY
    }
}
EOF
ln -sf /etc/nginx/sites-available/$APP /etc/nginx/sites-enabled/$APP
if [[ "$HTTP_PORT" == "80" || "$HTTPS_PORT" == "443" ]]; then rm -f /etc/nginx/sites-enabled/default; fi
nginx -t
systemctl enable nginx >/dev/null
systemctl reload nginx || systemctl restart nginx
c_ok "Nginx พร้อม (HTTP $HTTP_PORT, HTTPS $HTTPS_PORT)"

# ---------- 8. Let's Encrypt (ถ้ามีโดเมน) ----------
if [[ "$DOMAIN" != "_" && -n "$LE_EMAIL" ]]; then
  c_step "ขอใบรับรอง Let's Encrypt สำหรับ $DOMAIN"
  apt-get install -y -q certbot
  mkdir -p /var/www/html
  if certbot certonly --webroot -w /var/www/html -d "$DOMAIN" -m "$LE_EMAIL" \
       --agree-tos --non-interactive --keep-until-expiring; then
    ln -sf "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" "$SSL_DIR/cert.pem"
    ln -sf "/etc/letsencrypt/live/$DOMAIN/privkey.pem" "$SSL_DIR/key.pem"
    mkdir -p /etc/letsencrypt/renewal-hooks/deploy
    printf '#!/bin/sh\nsystemctl reload nginx\n' >/etc/letsencrypt/renewal-hooks/deploy/$APP-nginx
    chmod 755 /etc/letsencrypt/renewal-hooks/deploy/$APP-nginx
    nginx -t && systemctl reload nginx
    c_ok "ใช้ใบรับรอง Let's Encrypt แล้ว (ต่ออายุอัตโนมัติ)"
  else
    c_warn "ขอใบรับรองไม่สำเร็จ (ตรวจว่าโดเมนชี้มาที่เครื่องนี้และเปิดพอร์ต 80) ใช้ใบรับรองเซ็นเองไปก่อน"
  fi
fi

# ---------- 8.5 DNS ในวง LAN (ให้ spore.ino ส่งมาที่เครื่องนี้โดยไม่ต้องแก้ไฟล์) ----------
if [[ "$LAN_DNS" == "1" ]]; then
  c_step "ตั้งค่า DNS ในวง LAN: ${LAN_DNS_NAMES// /, } -> $IP"
  apt-get install -y -q dnsmasq bind9-dnsutils
  UPSTREAM=$(awk '/^nameserver/{print $2}' /etc/resolv.conf | grep -v -e '^127\.' -e '^::1$' -e "^$IP\$" || true)
  [[ -n "$UPSTREAM" ]] || UPSTREAM="1.1.1.1 8.8.8.8"
  {
    echo "# สร้างโดย Nong Spore AI install.sh"
    echo "listen-address=$IP"
    echo "bind-interfaces"
    echo "no-resolv"
    echo "domain-needed"
    echo "bogus-priv"
    echo "cache-size=1000"
    for u in $UPSTREAM; do echo "server=$u"; done
    for n in $LAN_DNS_NAMES; do echo "address=/$n/$IP"; done
  } >/etc/dnsmasq.d/$APP.conf
  # ไม่ให้ dnsmasq ไปแก้ resolv.conf ของเครื่องนี้
  grep -q '^DNSMASQ_EXCEPT=' /etc/default/dnsmasq 2>/dev/null || echo 'DNSMASQ_EXCEPT="lo"' >>/etc/default/dnsmasq
  systemctl enable dnsmasq >/dev/null
  systemctl restart dnsmasq || die "เปิด dnsmasq ไม่สำเร็จ (พอร์ต 53 ถูกใช้อยู่?) ดู: journalctl -u dnsmasq -n 30"
  for n in $LAN_DNS_NAMES; do
    GOT=$(dig +short +time=2 +tries=1 @"$IP" "$n" A | tail -n1)
    [[ "$GOT" == "$IP" ]] && c_ok "$n -> $IP" || c_warn "ทดสอบ DNS $n ได้ '$GOT' (คาดว่า $IP)"
  done
  GOT=$(dig +short +time=3 +tries=1 @"$IP" github.com A | tail -n1)
  [[ -n "$GOT" ]] && c_ok "ชื่อเว็บอื่นยังค้นหาได้ปกติ (github.com -> $GOT)" || c_warn "DNS ส่งต่อไปยัง $UPSTREAM ไม่สำเร็จ"
else
  rm -f /etc/dnsmasq.d/$APP.conf
  systemctl is-active --quiet dnsmasq && systemctl restart dnsmasq || true
fi

# ---------- 9. สำรองฐานข้อมูลรายวัน ----------
c_step "ตั้งค่าสำรองฐานข้อมูลทุกวัน (เก็บ 14 วัน)"
mkdir -p /var/backups/$APP; chmod 700 /var/backups/$APP
cat >/etc/cron.daily/$APP-backup <<EOF
#!/bin/sh
mariadb-dump --single-transaction $DB_NAME | gzip > /var/backups/$APP/\$(date +%F).sql.gz
find /var/backups/$APP -name '*.sql.gz' -mtime +14 -delete
EOF
chmod 755 /etc/cron.daily/$APP-backup
c_ok "สำรองไว้ที่ /var/backups/$APP"

# ---------- 10. ตรวจสอบ ----------
c_step "ตรวจสอบระบบ"
for i in {1..15}; do
  if curl -fsk "https://127.0.0.1:$HTTPS_PORT/healthz" >/dev/null; then c_ok "เว็บตอบสนองปกติ (HTTPS)"; break; fi
  sleep 1
  [[ $i == 15 ]] && die "เว็บไม่ตอบสนอง ดู log ด้วย: journalctl -u $APP -n 50"
done
CODE=$(curl -sk -o /dev/null -w '%{http_code}' -X POST "https://127.0.0.1:$HTTPS_PORT/api/ingest" \
  -H 'Content-Type: application/json' -H 'X-Device-Token: wrong-token' -d '{}')
[[ "$CODE" == "401" ]] && c_ok "/api/ingest พร้อมรับข้อมูลจากบอร์ด (token ผิดถูกปฏิเสธ)" \
  || c_warn "/api/ingest ตอบ $CODE (คาดว่า 401)"

if [[ -n "$LAN_DEVICE_TOKEN" ]]; then
  FIRST_NAME=${LAN_DNS_NAMES%% *}
  CODE=$(curl -sk -o /dev/null -w '%{http_code}' --resolve "$FIRST_NAME:$HTTPS_PORT:$IP" -X POST "https://$FIRST_NAME:$HTTPS_PORT/api/ingest" \
    -H 'Content-Type: application/json' -H "X-Device-Token: $LAN_DEVICE_TOKEN" -H 'X-Dry-Run: 1' -d '{}')
  [[ "$CODE" == "200" ]] && c_ok "จำลองบอร์ด spore.ino ส่งข้อมูลถึง https://$FIRST_NAME/api/ingest สำเร็จ" \
    || c_warn "จำลองบอร์ดส่งข้อมูลได้รหัส $CODE (คาดว่า 200)"
fi
HOST=$([[ "$DOMAIN" != "_" ]] && echo "$DOMAIN" || echo "$IP")
HTTPS_URL="https://${HOST}$([[ "$HTTPS_PORT" == "443" ]] || echo ":$HTTPS_PORT")"
{
  echo "Nong Spore AI - ติดตั้งเมื่อ $(date '+%F %T')"
  echo "URL หน้าเว็บ          : $HTTPS_URL"
  if [[ -n "$NEW_ADMIN_PASS" ]]; then
    echo "ผู้ใช้หน้าเว็บ         : $ADMIN_USER"
    echo "รหัสผ่านหน้าเว็บ      : $NEW_ADMIN_PASS"
  fi
  echo "SERVER_URL (spore.ino)  : $HTTPS_URL/api/ingest"
  echo "DEVICE_TOKEN (spore.ino): $DEVICE_TOKEN"
  if [[ -n "$LAN_DEVICE_TOKEN" ]]; then
    echo "token สำหรับบอร์ดใน LAN : $LAN_DEVICE_TOKEN (รับเฉพาะบอร์ดในวง LAN)"
  fi
  if [[ "$LAN_DNS" == "1" ]]; then
    echo "DNS ของเราเตอร์ Wi-Fi  : $IP  (บอร์ดส่งไป ${LAN_DNS_NAMES} จะมาถึงเครื่องนี้)"
  fi
} > "$CRED_FILE.new"
if [[ -z "$NEW_ADMIN_PASS" && -f "$CRED_FILE" ]]; then
  grep -E 'ผู้ใช้หน้าเว็บ|รหัสผ่านหน้าเว็บ' "$CRED_FILE" >> "$CRED_FILE.new" || true
fi
mv "$CRED_FILE.new" "$CRED_FILE"; chmod 600 "$CRED_FILE"

echo
echo "================================================================"
cat "$CRED_FILE"
echo "----------------------------------------------------------------"
echo "ข้อมูลนี้บันทึกไว้ที่ $CRED_FILE (อ่านได้เฉพาะ root)"
echo "ตั้งค่าในเฟิร์มแวร์ spore.ino ให้ตรงกับด้านบน:"
echo "  const char* SERVER_URL   = \"$HTTPS_URL/api/ingest\";"
echo "  const char* DEVICE_TOKEN = \"$DEVICE_TOKEN\";"
echo "  (หรือถ้าไม่อยากแก้เฟิร์มแวร์ ให้รันใหม่ด้วย DEVICE_TOKEN=<ค่าในเฟิร์มแวร์> bash install.sh)"
if [[ "$DOMAIN" == "_" || -z "$LE_EMAIL" ]]; then
  echo "ใบรับรองเป็นแบบเซ็นเอง: เบราว์เซอร์จะเตือนครั้งแรก ให้กด 'ดำเนินการต่อ' ได้"
  echo "  (บอร์ด ESP32 ใช้ setInsecure() จึงเชื่อมต่อได้ตามปกติ)"
fi
echo "เพิ่ม/ลบผู้ใช้และเปลี่ยนรหัสผ่าน: ทำได้ในหน้าเว็บ ส่วน 'ผู้ใช้งาน'"
echo "เปลี่ยนรหัสผ่าน admin: nong-spore-change-password        (พิมพ์รหัสใหม่เอง)"
echo "ลืมรหัสผ่าน admin   : nong-spore-reset-password [ชื่อผู้ใช้] (สุ่มรหัสใหม่)"
echo "อัปเดตเวอร์ชัน: git pull แล้ว bash install.sh อีกครั้ง"
echo "ดู log: journalctl -u $APP -f"
echo "พอร์ตที่ใช้:"
echo "  - $HTTPS_PORT/tcp  HTTPS หน้าเว็บและ API (Nginx)  <- เปิด firewall"
echo "  - $HTTP_PORT/tcp   HTTP (พาไป HTTPS)               <- เปิด firewall"
echo "  - 8000/tcp  Gunicorn (ฟังเฉพาะ 127.0.0.1 ไม่ต้องเปิด)"
echo "  - 3306/tcp  MariaDB (ฟังเฉพาะ localhost ไม่ต้องเปิด)"
echo "================================================================"
