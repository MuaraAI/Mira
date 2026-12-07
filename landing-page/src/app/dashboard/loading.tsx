const bar = "animate-pulse rounded-full bg-[#EAF3F9]";

/**
 * Kerangka halaman dashboard saat pindah route.
 * Shell (sidebar, header) tetap tampil karena berada di layout; hanya isi utama
 * yang diganti kerangka ini supaya tidak ada layar kosong tanpa informasi.
 */
export default function DashboardLoading() {
  return (
    <div role="status" aria-live="polite" aria-busy="true" className="min-w-0">
      <span className="sr-only">Memuat halaman dashboard...</span>

      <div className="mb-4 border-b-[1px] border-stroke pb-3.5 sm:mb-6 sm:pb-5">
        <div className={`${bar} h-3 w-20`} />
        <div className={`${bar} mt-3 h-7 w-52 max-w-[70%] sm:h-8`} />
        <div className={`${bar} mt-2.5 h-3 w-full max-w-md`} />
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {Array.from({ length: 4 }).map((_, i) => (
          <div
            key={i}
            className="rounded-[16px] border-[1px] border-stroke bg-white p-4"
          >
            <div className={`${bar} h-2.5 w-16`} />
            <div className={`${bar} mt-3 h-6 w-24`} />
            <div className={`${bar} mt-3 h-2.5 w-full`} />
          </div>
        ))}
      </div>

      <div className="mt-4 rounded-[16px] border-[1px] border-stroke bg-white p-4 sm:p-5">
        <div className="flex items-center justify-between gap-3">
          <div className={`${bar} h-3.5 w-36`} />
          <div className={`${bar} h-7 w-20`} />
        </div>
        <div className="mt-4 space-y-3">
          {Array.from({ length: 5 }).map((_, i) => (
            <div key={i} className="flex items-center gap-3">
              <div className={`${bar} h-9 w-9 shrink-0 rounded-[10px]`} />
              <div className="min-w-0 flex-1 space-y-2">
                <div className={`${bar} h-3`} style={{ width: `${72 - i * 7}%` }} />
                <div className={`${bar} h-2.5 w-1/3`} />
              </div>
              <div className={`${bar} hidden h-6 w-14 sm:block`} />
            </div>
          ))}
        </div>
      </div>

      <p className="mt-4 text-center font-mono text-[11px] text-secondary">
        Memuat halaman...
      </p>
    </div>
  );
}
