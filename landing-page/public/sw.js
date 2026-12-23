const CACHE_NAME = "ubsi-pwa-v5";
const PRECACHE_URLS = [
  "/offline.html",
  "/manifest.webmanifest",
  "/pwa/icon-192.png",
  "/pwa/icon-512.png",
  "/maskot/mura-offline.png",
];

self.addEventListener("install", (event) => {
  // Precache best-effort: 1 URL 404 tidak boleh mematikan seluruh PWA
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) =>
      Promise.allSettled(PRECACHE_URLS.map((url) => cache.add(url).catch(() => undefined)))),
  );
  event.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/v1/") || url.pathname.startsWith("/api/")) return;
  // Dashboard/login tetap kena fallback offline saat navigasi penuh, tapi request RSC/asetnya jangan di-cache.
  if ((url.pathname.startsWith("/dashboard") || url.pathname === "/login") && request.mode !== "navigate") return;

  // Aset ber-hash (immutable): cache-first, tidak perlu fetch ulang tiap load.
  if (url.pathname.startsWith("/_next/static/")) {
    event.respondWith(
      caches.match(request).then(
        (cached) =>
          cached ||
          fetch(request).then((response) => {
            if (response.ok) {
              const clone = response.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(request, clone));
            }
            return response;
          }),
      ),
    );
    return;
  }

  // Aset bernama tetap (ikon/font): tampilkan cache dulu, perbarui di background.
  if (url.pathname.startsWith("/fonts/") || url.pathname.startsWith("/pwa/")) {
    event.respondWith(
      caches.match(request).then((cached) => {
        const fetched = fetch(request)
          .then((response) => {
            if (response.ok) {
              const clone = response.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(request, clone));
            }
            return response;
          })
          .catch(() => cached);
        return cached || fetched;
      }),
    );
    return;
  }

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(async () => {
        const offline = await caches.match("/offline.html");
        return offline || new Response("Mira sedang offline. Periksa koneksi internet lalu muat ulang.", {
          status: 503,
          headers: { "Content-Type": "text/plain; charset=utf-8" },
        });
      }),
    );
  }
});

// W3C Web Push: tampilkan notifikasi native saat push masuk di background
self.addEventListener("push", (event) => {
  let payload = {};
  try {
    const parsed = event.data ? event.data.json() : {};
    payload = parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    payload = { title: "Mira", body: event.data ? event.data.text() : "Notifikasi baru" };
  }
  const title = payload.title || "Mira";
  const options = {
    body: payload.body || "",
    icon: "/pwa/icon-192.png",
    badge: "/pwa/icon-192.png",
    tag: payload.tag || "mira-general",
    renotify: true,
    vibrate: [120, 60, 120],
    timestamp: Date.now(),
    // Pengingat absen tetap di layar sampai disentuh, supaya tidak terlewat.
    requireInteraction: typeof payload.tag === "string" && payload.tag.indexOf("absen-") === 0,
    data: { url: payload.url || "/dashboard" },
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

// Browser merotasi endpoint push (rotasi kunci, kedaluwarsa): daftarkan ulang
// ke server, endpoint subscribe di backend upsert sehingga idempoten.
self.addEventListener("pushsubscriptionchange", (event) => {
  event.waitUntil(
    (async () => {
      if (!event.newSubscription) return; // langganan batal oleh user: biarkan server prune via 404/410
      const raw = event.newSubscription.toJSON();
      if (!raw.endpoint || !raw.keys || !raw.keys.p256dh || !raw.keys.auth) return;
      const base = new URL("/dashboard", self.location.origin).origin;
      // Ambil device_name dari baris lama yang tersimpan di IndexedDB fallback
      // (biarkan kosong -> backend memakai "Browser" untuk upsert & dedup).
      await fetch(base + "/api/pwa-push-resubscribe", {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          "X-Requested-With": "sw",
        },
        body: JSON.stringify({ endpoint: raw.endpoint, keys: raw.keys }),
      }).catch(() => undefined);
    })(),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = event.notification.data && event.notification.data.url ? event.notification.data.url : "/dashboard";
  let targetUrl = new URL("/dashboard", self.location.origin).href;
  try {
    const parsed = new URL(target, self.location.origin);
    if (parsed.origin === self.location.origin) {
      targetUrl = parsed.href;
    }
  } catch {}
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clientList) => {
      // Utamakan tab yang SUDAH di halaman target: jangan reload tab lain
      const same = clientList.find((client) => client.url === targetUrl);
      if (same && "focus" in same) return same.focus();
      for (const client of clientList) {
        if (new URL(client.url).origin === self.location.origin && "focus" in client) {
          client.navigate(targetUrl).catch(() => {});
          return client.focus();
        }
      }
      return self.clients.openWindow(targetUrl);
    }),
  );
});
