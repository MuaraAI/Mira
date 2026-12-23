import type { PDFDocumentProxy, RenderTask } from "pdfjs-dist";

type PdfJs = typeof import("pdfjs-dist");
let loader: Promise<PdfJs> | null = null;

/** pdf.js dimuat hanya saat dibutuhkan, supaya halaman lain tetap ringan. */
function pdfjs(): Promise<PdfJs> {
  loader ??= import("pdfjs-dist").then((lib) => {
    lib.GlobalWorkerOptions.workerSrc = "/pdfjs/pdf.worker.min.mjs";
    return lib as unknown as PdfJs;
  });
  return loader;
}

let warmed = false;

/**
 * Panaskan pdf.js (modul + worker ~375 KiB gzip) saat pengguna menunjukkan niat membuka
 * pratinjau (hover/fokus/sentuh tombol), bukan saat halaman dibuka: daftar tugas yang hanya
 * dilihat tidak perlu mengunduh worker PDF.
 */
export function preloadPdfjs() {
  if (typeof window === "undefined" || warmed) return;
  warmed = true;
  void pdfjs().catch(() => {
    loader = null;
    warmed = false;
  });
  void fetch("/pdfjs/pdf.worker.min.mjs", { priority: "low" } as RequestInit).catch(() => {});
}

/** Spesifikasi PDF mengizinkan "%PDF-" muncul di 1024 byte pertama (mis. setelah spasi atau BOM). */
export async function isPdfBlob(blob: Blob) {
  const head = new Uint8Array(await blob.slice(0, 1024).arrayBuffer());
  const marker = [0x25, 0x50, 0x44, 0x46, 0x2d]; // %PDF-
  for (let i = 0; i + marker.length <= head.length; i++) {
    if (marker.every((byte, j) => head[i + j] === byte)) return true;
  }
  return false;
}

export async function openPdf(blob: Blob): Promise<PDFDocumentProxy> {
  const lib = await pdfjs();
  const data = new Uint8Array(await blob.arrayBuffer());
  const task = lib.getDocument({ data });
  try {
    return await task.promise;
  } catch (err) {
    void task.destroy().catch(() => {}); // PDF rusak/terkunci: worker jangan tertinggal
    throw err;
  }
}

/** Hentikan worker dan transport milik dokumen (pdf.js tidak membersihkannya sendiri). */
export function closePdf(doc: PDFDocumentProxy | null | undefined) {
  if (doc) void doc.loadingTask.destroy().catch(() => {});
}

async function pageText(doc: PDFDocumentProxy, n: number): Promise<string> {
  const page = await doc.getPage(n);
  const content = await page.getTextContent();
  const rows = new Map<number, { x: number; text: string }[]>();
  for (const item of content.items) {
    if (!("str" in item) || !item.str.trim()) continue;
    const y = Math.round(item.transform[5] / 3);
    const row = rows.get(y) ?? [];
    row.push({ x: item.transform[4], text: item.str });
    rows.set(y, row);
  }
  page.cleanup();
  return [...rows.entries()]
    .sort((a, b) => b[0] - a[0])
    .map(([, row]) => row.sort((a, b) => a.x - b.x).map((c) => c.text).join(" ").replace(/\s+/g, " ").trim())
    .join("\n");
}

/** Teks per halaman (baris disusun ulang dari posisi vertikal), diambil beberapa halaman sekaligus. */
export async function extractPages(doc: PDFDocumentProxy, maxPages = 60, isCancelled: () => boolean = () => false): Promise<string[]> {
  const total = Math.min(doc.numPages, maxPages);
  const out: string[] = new Array(total).fill("");
  const batch = 4;
  for (let start = 1; start <= total; start += batch) {
    if (isCancelled()) break;
    const numbers = Array.from({ length: Math.min(batch, total - start + 1) }, (_, i) => start + i);
    const texts = await Promise.all(numbers.map((n) => pageText(doc, n)));
    texts.forEach((text, i) => (out[start + i - 1] = text));
  }
  return out;
}

/** Rasio tinggi/lebar tiap halaman, supaya tempat halaman tidak melompat saat digambar. */
export async function pageRatios(doc: PDFDocumentProxy, limit = 120): Promise<number[]> {
  const total = Math.min(doc.numPages, limit);
  const ratios = await Promise.all(
    Array.from({ length: total }, async (_, i) => {
      const page = await doc.getPage(i + 1);
      const v = page.getViewport({ scale: 1 });
      page.cleanup();
      return v.height / v.width;
    }),
  );
  return ratios;
}

/** Batas lebar bitmap supaya zoom besar di HP tidak menghabiskan memori. */
const MAX_BITMAP_WIDTH = 2600;

export function renderPage(
  doc: PDFDocumentProxy,
  pageNumber: number,
  canvas: HTMLCanvasElement,
  cssWidth: number,
): { promise: Promise<void>; cancel: () => void } {
  let task: RenderTask | null = null;
  let cancelled = false;
  const promise = (async () => {
    const page = await doc.getPage(pageNumber);
    try {
      if (cancelled) return;
      const base = page.getViewport({ scale: 1 });
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const pixelWidth = Math.min(cssWidth * dpr, MAX_BITMAP_WIDTH);
      const viewport = page.getViewport({ scale: pixelWidth / base.width });
      // Gambar di kanvas cadangan lalu salin, supaya halaman tidak berkedip kosong saat digambar ulang.
      const buffer = document.createElement("canvas");
      buffer.width = Math.floor(viewport.width);
      buffer.height = Math.floor(viewport.height);
      const ctx = buffer.getContext("2d");
      if (!ctx) return;
      task = page.render({ canvas: buffer, canvasContext: ctx, viewport });
      await task.promise;
      if (cancelled) return;
      canvas.width = buffer.width;
      canvas.height = buffer.height;
      canvas.getContext("2d")?.drawImage(buffer, 0, 0);
    } finally {
      page.cleanup();
    }
  })();
  return {
    promise,
    cancel: () => {
      cancelled = true;
      task?.cancel();
    },
  };
}
