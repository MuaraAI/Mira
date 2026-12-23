"use client";

import { useEffect, useState } from "react";
import { isIosNotInstalled } from "@/lib/pwa-push";

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

/**
 * Tombol "Download App": memicu prompt install PWA native di Android/Chrome.
 * Di iOS, buka panduan "Tambahkan ke Layar Utama" di /panduan#notifikasi-pwa.
 * Di browser desktop tanpa dukungan install, fallback smooth-scroll ke #cara-pakai.
 */
export function InstallAppButton({ className }: { className?: string }) {
  const [installPrompt, setInstallPrompt] = useState<BeforeInstallPromptEvent | null>(null);

  useEffect(() => {
    const handler = (event: Event) => {
      event.preventDefault();
      setInstallPrompt(event as BeforeInstallPromptEvent);
    };
    window.addEventListener("beforeinstallprompt", handler);
    return () => window.removeEventListener("beforeinstallprompt", handler);
  }, []);

  const openManualGuide = () => {
    if (isIosNotInstalled()) {
      window.location.assign("/panduan#notifikasi-pwa");
      return;
    }
    document.getElementById("cara-pakai")?.scrollIntoView({ behavior: "smooth" });
  };

  const handleClick = async () => {
    if (installPrompt) {
      try {
        await installPrompt.prompt();
        await installPrompt.userChoice.catch(() => undefined);
      } catch {
        // Prompt native gagal (mis. sudah terpasang): pakai panduan manual.
        openManualGuide();
      } finally {
        setInstallPrompt(null);
      }
      return;
    }
    openManualGuide();
  };

  return (
    <button type="button" onClick={handleClick} className={className}>
      Pasang Aplikasi (PWA)
    </button>
  );
}
