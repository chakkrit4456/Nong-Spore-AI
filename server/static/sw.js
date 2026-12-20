// Service worker ของ Nong Spore AI: ทำให้ติดตั้งเป็นแอปได้ และมีหน้าออฟไลน์
// ข้อมูลโรงเรือน (/api/) ไม่ถูกเก็บในแคช ต้องสดจากเซิร์ฟเวอร์เสมอ
const V = "ns-v1";
const PRE = ["/offline.html", "/icons/icon-192.png", "/icons/icon-512.png", "/img/nong-spore-icon.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(V).then(c => c.addAll(PRE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys()
    .then(ks => Promise.all(ks.filter(k => k !== V).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", e => {
  const r = e.request, u = new URL(r.url);
  if (r.method !== "GET" || u.origin !== location.origin) return;
  if (u.pathname.startsWith("/api/") || u.pathname.startsWith("/line-img/")) return;
  if (r.mode === "navigate") {
    e.respondWith(fetch(r).catch(() => caches.match("/offline.html")));
    return;
  }
  if (/^\/(icons|img|vendor)\//.test(u.pathname)) {
    // ใช้ของในแคชก่อนให้เปิดเร็ว แล้วอัปเดตเบื้องหลัง
    e.respondWith(caches.open(V).then(async c => {
      const hit = await c.match(r);
      const net = fetch(r).then(res => { if (res.ok) c.put(r, res.clone()); return res; }).catch(() => hit);
      return hit || net;
    }));
  }
});
