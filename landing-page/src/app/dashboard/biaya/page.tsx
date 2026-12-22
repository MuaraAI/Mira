"use client";

import Link from "next/link";
import { useState, type FormEvent, type ReactNode } from "react";
import { AlertTriangle, CheckCircle2, CreditCard, Loader2, Lock, ReceiptText, Wallet } from "lucide-react";
import { apiFetch, ApiError, clearApiCache, notifyAuthChanged, useApi, type ApiError as ApiErrorType } from "@/lib/api";
import { useCapabilities } from "@/lib/capabilities";
import type { MeLinks } from "@/components/CampusSystemsCard";
import {
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  inputClass,
  primaryButtonClass,
} from "@/components/dashboard-ui";

interface ProfileData {
  nim: string | null;
  nama: string | null;
  tahun_masuk: string | null;
  kelas: string | null;
  fakultas: string | null;
  prodi: string | null;
  kampus: string | null;
  email: string | null;
  telepon: string | null;
  tagihan_belum_terbayar: boolean;
  pengumuman: { tanggal_mulai: string | null; tanggal_selesai: string | null; judul: string; isi: string }[];
}

interface Angsuran {
  ke: number;
  status: "LUNAS" | "BELUM_LUNAS";
  nominal: number | null;
  jatuh_tempo: string | null;
}

interface BillingData {
  saldo_ubsi: number | null;
  semester: string | null;
  bayar_lunas: number | null;
  angsuran: Angsuran[];
  kip: { tersedia: boolean; items: { nama: string; nominal: number }[]; total: number | null } | null;
}

interface PaymentItem {
  order_id: string | null;
  jenis: string;
  periode: string | null;
  nominal: number | null;
  tanggal: string | null;
  atas_nama: string | null;
  nim: string | null;
  pembayaran: string | null;
  bank_merchant: string | null;
  virtual_account: string | null;
  tipe: string | null;
  status: string | null;
}

interface FeeCategory {
  slug: string;
  nama: string;
  status: "BUKA" | "DITUTUP";
  tgl_buka: string | null;
  tgl_tutup: string | null;
  nominal: number | null;
  deskripsi: string;
  perhatian: string;
}

interface FeesData {
  saldo_ubsi: number | null;
  kategori: FeeCategory[];
}

interface WalletData {
  saldo_ubsi: number | null;
  motionpay: { registered: boolean | null; saldo: number | null };
  inbox: { judul: string; tanggal: string | null }[] | null;
}

function rupiah(value: number | null | undefined) {
  if (value === null || value === undefined) return "-";
  return `Rp ${Math.round(value).toLocaleString("id-ID")}`;
}

function tanggal(value: string | null | undefined) {
  if (!value) return "-";
  const [datePart, timePart] = value.split(" ");
  const [y, m, d] = datePart.split("-");
  if (!y || !m || !d) return value;
  return `${d}/${m}/${y}${timePart ? ` ${timePart.slice(0, 5)}` : ""}`;
}

function Panel({
  title,
  loading,
  error,
  onRetry,
  children,
  icon,
}: {
  title: string;
  loading: boolean;
  error: ApiErrorType | null;
  onRetry?: () => void;
  children: ReactNode;
  icon?: ReactNode;
}) {
  return (
    <section className="glass-card min-w-0 space-y-4 border-l-4 border-l-[#0369A1] p-5 sm:p-6">
      <div className="flex items-center gap-2 border-b border-stroke pb-3">
        {icon}
        <h2 className="font-display text-base font-bold text-foreground">{title}</h2>
      </div>
      {loading ? (
        <LoadingState label={`Memuat ${title}`} />
      ) : error ? (
        <ErrorState error={error} onRetry={onRetry} />
      ) : (
        children
      )}
    </section>
  );
}

function StatusBadge({ status }: { status: string }) {
  const open = status === "BUKA" || status === "LUNAS" || status === "SUKSES";
  return (
    <span
      className={`inline-flex shrink-0 items-center px-2 py-0.5 font-mono text-[10px] font-bold uppercase tracking-wider ${
        open ? "bg-[#F0FDFA] text-[#0F766E]" : "bg-[#FFF7ED] text-[#92400E]"
      }`}
    >
      {status.replace("_", " ")}
    </span>
  );
}

export default function BiayaPage() {
  const { data: capabilities, loading: capLoading } = useCapabilities();
  const enabled = capabilities?.bsiid?.enabled ?? false;
  const meApi = useApi<MeLinks>("/v1/auth/me");
  const linked = Boolean(meApi.data?.links?.bsiid?.linked);
  const needsRelink = meApi.data?.links?.bsiid?.status === "needs_relink";
  const active = enabled && linked;

  const [linkPassword, setLinkPassword] = useState("");
  const [linking, setLinking] = useState(false);
  const [linkFeedback, setLinkFeedback] = useState<{ ok: boolean; message: string } | null>(null);

  async function submitBsiidLink(event: FormEvent) {
    event.preventDefault();
    if (!linkPassword.trim() || linking) return;
    setLinking(true);
    setLinkFeedback(null);
    try {
      await apiFetch("/v1/auth/credentials", {
        method: "POST",
        json: { system: "bsiid", password: linkPassword.trim() },
      });
      setLinkPassword("");
      setLinkFeedback({ ok: true, message: "BSI.ID berhasil ditautkan. Memuat data pembayaran..." });
      clearApiCache("/v1/auth/me");
      clearApiCache("/v1/auth/security");
      clearApiCache("/v1/bsiid/");
      notifyAuthChanged();
      meApi.reload();
    } catch (err) {
      const apiErr = err instanceof ApiError ? err : null;
      setLinkFeedback({
        ok: false,
        message: apiErr?.message ?? "Gagal menautkan BSI.ID. Coba lagi.",
      });
    } finally {
      setLinking(false);
    }
  }

  const profileApi = useApi<ProfileData>(active ? "/v1/bsiid/profile" : "");
  const billingApi = useApi<BillingData>(active ? "/v1/bsiid/billing" : "");
  const paymentsApi = useApi<{ items: PaymentItem[] }>(active ? "/v1/bsiid/payments" : "");
  const feesApi = useApi<FeesData>(active ? "/v1/bsiid/fees" : "");
  const walletApi = useApi<WalletData>(active ? "/v1/bsiid/wallet" : "");

  if (capLoading && !capabilities) return <LoadingState label="Memuat layanan kampus" />;

  return (
    <div className="min-w-0 space-y-5">
      <PageHeader
        title="Biaya Kuliah"
        description="Tagihan, angsuran, riwayat pembayaran, saldo BSI Pay, dan info biaya dari BSI.ID E-KTM."
        action={
          <span className="shrink-0 border border-amber-300 bg-amber-100 px-2 py-1 font-mono text-[10px] font-bold uppercase tracking-wider text-amber-800">
            Beta
          </span>
        }
      />

      {!enabled ? (
        <EmptyState
          title="Layanan BSI.ID belum aktif"
          description="Fitur pembayaran masih beta dan belum dibuka di Mira. Coba lagi nanti."
        />
      ) : meApi.loading && !meApi.data ? (
        <LoadingState label="Memeriksa tautan BSI.ID" />
      ) : meApi.error ? (
        <ErrorState error={meApi.error} onRetry={meApi.reload} />
      ) : !linked ? (
        <div className="glass-card overflow-hidden border-2 border-amber-300">
          <div className="flex items-start gap-4 border-b-2 border-dashed border-amber-200 bg-amber-50 p-5 sm:p-6">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center border-2 border-amber-300 bg-white text-amber-700">
              <Lock className="h-6 w-6" aria-hidden="true" />
            </div>
            <div className="min-w-0 space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="bg-amber-200 px-2 py-0.5 font-mono text-[11px] font-bold uppercase tracking-wider text-amber-900">
                  Beta
                </span>
                <span className="font-mono text-[11px] font-bold uppercase tracking-wider text-amber-800">
                  Mode baca saja
                </span>
              </div>
              <h2 className="font-display text-lg font-bold tracking-tight text-foreground sm:text-xl">
                {needsRelink ? "Tautkan ulang BSI.ID" : "Biaya Kuliah masih terkunci"}
              </h2>
              <p className="text-sm leading-relaxed text-amber-900">
                {needsRelink
                  ? "Sesi atau password BSI.ID tersimpan sudah tidak berlaku. Masukkan password BSI.ID terbaru untuk membuka lagi."
                  : "Tautkan akun BSI.ID supaya tagihan, angsuran, riwayat bayar, dan saldo BSI Pay muncul di Mira."}
              </p>
            </div>
          </div>
          <div className="space-y-4 p-5 sm:p-6">
            <ul className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {[
                "Tagihan biaya kuliah dan angsuran",
                "Riwayat pembayaran beserta detailnya",
                "Info kategori biaya (seminar, wisuda, cuti)",
                "Saldo BSI Pay dan inbox",
              ].map((feature) => (
                <li key={feature} className="flex items-start gap-2 text-xs leading-relaxed text-secondary">
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" aria-hidden="true" />
                  {feature}
                </li>
              ))}
            </ul>
            <form onSubmit={submitBsiidLink} className="space-y-2">
              <label htmlFor="biaya-bsiid-password" className="block text-xs font-bold uppercase tracking-wider text-secondary">
                Password BSI.ID
              </label>
              <div className="flex flex-col gap-2 sm:flex-row">
                <input
                  id="biaya-bsiid-password"
                  type="password"
                  value={linkPassword}
                  onChange={(e) => setLinkPassword(e.target.value)}
                  autoComplete="current-password"
                  placeholder="Biasanya sama dengan password MyBest"
                  className={`${inputClass} min-w-0 flex-1`}
                  required
                />
                <button
                  type="submit"
                  disabled={linking}
                  className={`${primaryButtonClass} shrink-0 text-xs`}
                >
                  {linking && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                  {linking ? "Memeriksa..." : "Tautkan BSI.ID"}
                </button>
              </div>
            </form>
            {linkFeedback && (
              <p
                role="status"
                className={`text-xs leading-relaxed ${linkFeedback.ok ? "text-[#0F766E]" : "text-[#BE123C]"}`}
              >
                {linkFeedback.message}
              </p>
            )}
            <p className="border-t border-stroke/60 pt-3 text-[11px] leading-relaxed text-secondary">
              Password disimpan terenkripsi dan hanya dipakai untuk membaca BSI.ID. Bisa juga ditautkan atau dilepas lewat{" "}
              <Link href="/dashboard/sesi" className="font-medium text-[#0369A1] hover:underline">
                Sesi & Keamanan
              </Link>
              .
            </p>
          </div>
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <Panel
              title="Tagihan & Angsuran"
              loading={billingApi.loading && !billingApi.data}
              error={billingApi.error}
              onRetry={billingApi.reload}
              icon={<ReceiptText className="h-5 w-5 text-[#0369A1]" aria-hidden="true" />}
            >
              {billingApi.data && (
                <div className="space-y-4">
                  <div className="grid grid-cols-2 gap-2">
                    <div className="bg-[#F0F7FB] p-3">
                      <p className="font-mono text-[10px] uppercase text-secondary">Saldo UBSI</p>
                      <p className="mt-1 font-display text-lg font-bold tabular-nums text-foreground">
                        {rupiah(billingApi.data.saldo_ubsi)}
                      </p>
                    </div>
                    <div className="bg-[#F0F7FB] p-3">
                      <p className="font-mono text-[10px] uppercase text-secondary">Bayar Lunas</p>
                      <p className="mt-1 font-display text-lg font-bold tabular-nums text-foreground">
                        {rupiah(billingApi.data.bayar_lunas)}
                      </p>
                    </div>
                  </div>
                  <p className="text-sm font-semibold text-foreground">
                    {billingApi.data.semester ?? "Biaya kuliah"}
                  </p>
                  {billingApi.data.angsuran.length === 0 ? (
                    <p className="text-xs text-secondary">Belum ada rincian angsuran di halaman BSI.ID.</p>
                  ) : (
                    <ul className="divide-y divide-stroke/60">
                      {billingApi.data.angsuran.map((item) => (
                        <li key={item.ke} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                          <div className="min-w-0">
                            <p className="text-sm font-medium text-foreground">Angsuran ke-{item.ke}</p>
                            <p className="text-[11px] text-secondary">
                              {item.jatuh_tempo ? `Jatuh tempo ${tanggal(item.jatuh_tempo)}` : "Tanpa jatuh tempo"}
                            </p>
                          </div>
                          <div className="flex items-center gap-2 text-right">
                            <span className="font-mono text-sm tabular-nums text-foreground">
                              {rupiah(item.nominal)}
                            </span>
                            <StatusBadge status={item.status} />
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                  {billingApi.data.kip && (
                    <div className="space-y-1 border-t border-stroke/60 pt-3">
                      <p className="text-xs font-bold uppercase tracking-wider text-secondary">Tagihan KIP</p>
                      {billingApi.data.kip.items.map((item) => (
                        <div key={item.nama} className="flex justify-between gap-2 text-xs">
                          <span className="text-secondary">{item.nama}</span>
                          <span className="font-mono tabular-nums text-foreground">{rupiah(item.nominal)}</span>
                        </div>
                      ))}
                      <div className="flex justify-between gap-2 text-xs font-bold">
                        <span>Total Bayar</span>
                        <span className="font-mono tabular-nums">{rupiah(billingApi.data.kip.total)}</span>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </Panel>

            <Panel
              title="BSI Pay & Inbox"
              loading={walletApi.loading && !walletApi.data}
              error={walletApi.error}
              onRetry={walletApi.reload}
              icon={<Wallet className="h-5 w-5 text-[#0369A1]" aria-hidden="true" />}
            >
              {walletApi.data && (
                <div className="space-y-4">
                  <div className="grid grid-cols-2 gap-2">
                    <div className="bg-[#F0F7FB] p-3">
                      <p className="font-mono text-[10px] uppercase text-secondary">Saldo BSI Pay</p>
                      <p className="mt-1 font-display text-lg font-bold tabular-nums text-foreground">
                        {walletApi.data.motionpay.registered
                          ? rupiah(walletApi.data.motionpay.saldo)
                          : "Belum aktivasi"}
                      </p>
                    </div>
                    <div className="bg-[#F0F7FB] p-3">
                      <p className="font-mono text-[10px] uppercase text-secondary">Saldo UBSI</p>
                      <p className="mt-1 font-display text-lg font-bold tabular-nums text-foreground">
                        {rupiah(walletApi.data.saldo_ubsi)}
                      </p>
                    </div>
                  </div>
                  <div>
                    <p className="mb-1.5 text-xs font-bold uppercase tracking-wider text-secondary">Inbox</p>
                    {walletApi.data.inbox === null ? (
                      <p className="text-xs text-secondary">Inbox BSI Pay sedang tidak bisa diambil.</p>
                    ) : walletApi.data.inbox.length === 0 ? (
                      <p className="text-xs text-secondary">Belum ada notifikasi BSI Pay.</p>
                    ) : (
                      <ul className="space-y-2">
                        {walletApi.data.inbox.map((item, index) => (
                          <li key={`${item.judul}-${index}`} className="border-b border-stroke/60 pb-2 last:border-0">
                            <p className="break-words text-xs leading-relaxed text-foreground">{item.judul}</p>
                            <p className="mt-0.5 font-mono text-[10px] text-secondary">{tanggal(item.tanggal)}</p>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>
              )}
            </Panel>
          </div>

          <Panel
            title="Info Kategori Biaya"
            loading={feesApi.loading && !feesApi.data}
            error={feesApi.error}
            onRetry={feesApi.reload}
            icon={<CreditCard className="h-5 w-5 text-[#0369A1]" aria-hidden="true" />}
          >
            {feesApi.data && (
              <ul className="grid grid-cols-1 gap-2 md:grid-cols-2">
                {feesApi.data.kategori.map((item) => (
                  <li key={item.slug} className="min-w-0 border border-stroke/70 p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-foreground">{item.nama}</span>
                      <StatusBadge status={item.status} />
                    </div>
                    <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 font-mono text-[11px] text-secondary">
                      {item.nominal !== null && <span>{rupiah(item.nominal)}</span>}
                      {item.tgl_buka && <span>Buka {tanggal(item.tgl_buka)}</span>}
                      {item.tgl_tutup && <span>Tutup {tanggal(item.tgl_tutup)}</span>}
                    </div>
                    {item.perhatian && (
                      <p className="mt-1.5 break-words text-[11px] leading-relaxed text-secondary">{item.perhatian}</p>
                    )}
                    {item.deskripsi && (
                      <details className="mt-1.5">
                        <summary className="cursor-pointer text-[11px] font-medium text-[#0369A1]">Detail</summary>
                        <p className="mt-1 break-words text-[11px] leading-relaxed text-secondary">{item.deskripsi}</p>
                      </details>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel
            title="Riwayat Pembayaran"
            loading={paymentsApi.loading && !paymentsApi.data}
            error={paymentsApi.error}
            onRetry={paymentsApi.reload}
            icon={<ReceiptText className="h-5 w-5 text-[#0369A1]" aria-hidden="true" />}
          >
            {paymentsApi.data &&
              (paymentsApi.data.items.length === 0 ? (
                <p className="text-xs text-secondary">Belum ada riwayat pembayaran.</p>
              ) : (
                <ul className="divide-y divide-stroke/60">
                  {paymentsApi.data.items.map((item, index) => (
                    <li key={item.order_id ?? index} className="py-2.5">
                      <details>
                        <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2">
                          <div className="min-w-0">
                            <p className="text-sm font-medium text-foreground">{item.jenis}</p>
                            <p className="break-all font-mono text-[10px] text-secondary">
                              {item.periode ? `Periode ${item.periode} · ` : ""}
                              {item.order_id ?? "-"}
                            </p>
                          </div>
                          <div className="flex shrink-0 items-center gap-2 text-right">
                            <div>
                              <p className="font-mono text-sm tabular-nums text-foreground">{rupiah(item.nominal)}</p>
                              <p className="font-mono text-[10px] text-secondary">{tanggal(item.tanggal)}</p>
                            </div>
                            {item.status && <StatusBadge status={item.status} />}
                          </div>
                        </summary>
                        <dl className="mt-2 grid grid-cols-1 gap-x-4 gap-y-1.5 bg-[#F7FAFC] p-3 text-[11px] sm:grid-cols-2">
                          {[
                            ["Pembayaran", item.pembayaran],
                            ["Atas Nama", item.atas_nama],
                            ["NIM", item.nim],
                            ["Bank / Merchant", item.bank_merchant],
                            ["Virtual Account", item.virtual_account],
                            ["Tipe", item.tipe],
                          ]
                            .filter(([, value]) => Boolean(value))
                            .map(([label, value]) => (
                              <div key={label} className="min-w-0">
                                <dt className="font-mono text-[10px] uppercase text-secondary">{label}</dt>
                                <dd className="break-all text-foreground">{value}</dd>
                              </div>
                            ))}
                        </dl>
                      </details>
                    </li>
                  ))}
                </ul>
              ))}
          </Panel>

          <Panel
            title="Profil E-KTM"
            loading={profileApi.loading && !profileApi.data}
            error={profileApi.error}
            onRetry={profileApi.reload}
            icon={<CreditCard className="h-5 w-5 text-[#0369A1]" aria-hidden="true" />}
          >
            {profileApi.data && (
              <div className="space-y-4">
                {profileApi.data.tagihan_belum_terbayar && (
                  <p className="flex items-start gap-2 bg-[#FFF7ED] p-3 text-xs leading-relaxed text-[#92400E]">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    BSI.ID menandai masih ada biaya kuliah yang belum terbayar. Cek rincian angsuran di atas.
                  </p>
                )}
                <dl className="grid grid-cols-1 gap-x-4 gap-y-2 text-xs sm:grid-cols-2">
                  {[
                    ["NIM", profileApi.data.nim],
                    ["Nama", profileApi.data.nama],
                    ["Tahun Masuk", profileApi.data.tahun_masuk],
                    ["Kelas", profileApi.data.kelas],
                    ["Fakultas", profileApi.data.fakultas],
                    ["Program Studi", profileApi.data.prodi],
                    ["Kampus", profileApi.data.kampus],
                    ["Email", profileApi.data.email],
                    ["Telepon", profileApi.data.telepon],
                  ].map(([label, value]) => (
                    <div key={label} className="min-w-0">
                      <dt className="font-mono text-[10px] font-bold uppercase text-secondary">{label}</dt>
                      <dd className="mt-0.5 break-words font-medium text-foreground">{value || "-"}</dd>
                    </div>
                  ))}
                </dl>
                {profileApi.data.pengumuman.length > 0 && (
                  <div className="space-y-2 border-t border-stroke/60 pt-3">
                    <p className="text-xs font-bold uppercase tracking-wider text-secondary">Pengumuman Pembayaran</p>
                    {profileApi.data.pengumuman.map((item, index) => (
                      <div key={index} className="space-y-1">
                        <p className="text-sm font-medium text-foreground">{item.judul}</p>
                        {(item.tanggal_mulai || item.tanggal_selesai) && (
                          <p className="font-mono text-[10px] text-secondary">
                            {tanggal(item.tanggal_mulai)} - {tanggal(item.tanggal_selesai)}
                          </p>
                        )}
                        <p className="break-words text-xs leading-relaxed text-secondary">{item.isi}</p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </Panel>

          <p className="text-[11px] leading-relaxed text-secondary">
            Data berasal dari BSI.ID E-KTM dan ditampilkan apa adanya dalam mode baca saja. Pembayaran dan
            pengubahan data tetap dilakukan di aplikasi BSI.ID atau portal kampus.
          </p>
        </>
      )}
    </div>
  );
}
