// Identitas kampus kontributor, dipetakan dari login GitHub. Jangan tambahkan NIM: NIM adalah username login MyBest.
export interface ContributorProfile {
  name: string;
  campus: string;
  className: string;
}

export const CONTRIBUTOR_PROFILES: Record<string, ContributorProfile> = {
  curzyori: { name: "Yuken Velino", campus: "UBSI Pontianak", className: "15.1C.30" },
  mykineid: { name: "Verzio Yamanansyah", campus: "UBSI Pontianak", className: "15.1B.30" },
  seeyaa77: { name: "Muhammad Raffli Aldiansyah", campus: "UBSI Pontianak", className: "15.1A.30" },
};
