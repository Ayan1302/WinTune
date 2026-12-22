# Code signing WinTune.exe: options, costs, and the honest recommendation

Status as of v1.22.0: **WinTune.exe is still unsigned.** Nothing in
this document is a purchase, an account, or a promise -- it is the
researched decision, prepared so the maintainer can act in one
sitting when ready. The release workflow template already contains
the signing steps, disabled until secrets exist (below). Prices and
eligibility were checked on **2026-12-22** against the sources at
the bottom; re-check before paying, because this market changes.

## Why sign at all

SmartScreen warns on WinTune.exe today because it is unsigned:
"unknown publisher". Signing puts a verified name on the file and
lets **publisher reputation** accumulate across releases, so the
warning eventually stops. Two honest limits, from Microsoft's own
guidance:

- **Signing is not instant trust.** A newly signed file still warns
  until it builds download/install reputation -- Microsoft gives no
  exact threshold; third-party summaries of its docs say typically
  several weeks and hundreds of clean installs. Signing every
  release with the *same* identity is what makes reputation carry
  over, so starting earlier matters more than starting perfectly.
- **EV no longer bypasses SmartScreen.** Microsoft removed the
  instant-trust behaviour for Extended Validation certificates in
  2024 and says paying the EV premium solely to avoid warnings is
  no longer justified. EV is for kernel drivers / enterprise
  requirements, not for WinTune. Do not buy EV for SmartScreen.

Until signed, the trust anchor stays what it is today: download
only from the official repo and verify the SHA256
([exe-and-smartscreen.md](exe-and-smartscreen.md)).

## The options (checked 2026-12-22)

| Option | Cost | Eligible for an individual developer in India? | CI signing | SmartScreen |
| --- | --- | --- | --- | --- |
| Azure Artifact Signing (formerly Trusted Signing), Basic | ~$9.99/month (5,000 signatures/month; Premium $99.99/month) | **No.** Individuals: USA/Canada only. Organisations: US, Canada, EU, UK, Australia, NZ, Japan, South Korea, Singapore, Switzerland, Norway, Israel -- India is not listed for either. Also needs a paid (not free/trial) Azure subscription | Yes, first-class GitHub Action + OIDC | Reputation builds over time; no instant trust |
| Certum **Open Source** Code Signing, cloud (SimplySign) | from **EUR 49/year** (1-year term) | Yes, if conditions hold: individual only, public **non-commercial** open-source project, project must visibly connect to you; certificate subject reads "Open Source Developer <name>" | Awkward: SimplySign needs the mobile-app authorisation flow, so unattended GitHub Actions signing is not the documented path -- expect to sign manually on Windows | Same reputation build-up |
| Certum **Standard** (OV) cloud (SimplySign), direct / reseller | EUR 209/year direct; reseller listings from ~$99/year (1 yr), ~$237 (3 yr) | Yes: individuals or companies, ID + utility bill; key in SimplySign cloud, no token shipping | Same SimplySign caveat as above | Same |
| SSL.com **IV** (individual validation) + **eSigner** cloud HSM | Cert $129/year (less per year on multi-year terms) **plus** eSigner Tier 1 $180/year (240 signings) = **~$309/year** all-in | Yes: IV exists precisely for individual developers; government ID required | **Yes, designed for it**: CodeSignTool / GitHub Action with username + password + credential ID + TOTP secret, no hardware | Same |
| Other OV CAs (Sectigo, DigiCert, GlobalSign) | Roughly $529-$996/year depending on CA and token/cloud option | Mostly organisation-oriented; check individual eligibility per CA | Token/HSM dependent | Same |
| EV certificates | $349-$1,272/year + key storage | Organisations only (generally) | Varies | **No advantage since 2024** -- do not buy for SmartScreen |
| Microsoft Store (MSIX) | Free signing by the Store | Worldwide | Store pipeline | No SmartScreen warning, but it is a different distribution channel/package, not a signature on the GitHub exe |

Notes that affect the real bill:

- Since June 2023 every publicly trusted code-signing key must live
  on certified hardware (token or cloud HSM) -- headline cert prices
  that exclude key storage (e.g. a $379 YubiKey, or an eSigner
  subscription) are not the total.
- Since 1 March 2026 a single certificate's validity is capped at
  ~460 days, so "3-year" offers are subscriptions with reissue, not
  one 3-year certificate.
- Reputation is tied to the signing identity. Switching CA/identity
  later can reset part of that trust, which argues for picking the
  sustainable option once rather than the absolute cheapest first.

## Recommendation for WinTune

**Azure Artifact Signing is the cheapest and cleanest option in
general, but it is not available to WinTune's maintainer today**
(individual in India; India is absent from both eligibility lists).
Do not create a foreign company or borrow an identity to get around
that -- if Microsoft extends eligibility to India, the template
already has the Azure path wired (below) and switching is a
secrets-only change, accepting the reputation reset.

Between the options that actually work from India:

1. **Best value, manual signing: Certum Open Source cloud,
   ~EUR 49/year.** WinTune is a public MIT project with no paid
   tier, which is exactly this certificate's terms -- as long as it
   stays non-commercial. The trade-off is workflow: signing happens
   by hand on Windows (SimplySign Desktop + phone authorisation)
   between the draft release being built and publishing it, and the
   checksum must be regenerated after signing. If WinTune ever
   charges money, this certificate no longer fits.
2. **Best automation, ~$309/year: SSL.com IV + eSigner Tier 1.**
   The only option here that signs unattended in GitHub Actions
   with documented tooling, keeping the current tag -> draft
   release flow untouched. Worth it when release cadence or
   download volume makes manual signing the bottleneck, or if
   WinTune becomes commercial.
3. **Middle ground: Certum Standard via a reseller (~$99/year).**
   No non-commercial restriction, still manual SimplySign signing.

Suggested sequencing: keep shipping unsigned with checksum guidance
until the published exe has real download volume; then start with
option 1 (reputation clock starts ticking for EUR 49), and move to
option 2 only when manual signing actually hurts. Whichever is
chosen, sign **every** release from then on with the same identity.

## What is already prepared (no secrets, nothing enabled)

`packaging/release-workflow-template.yml` (template only -- the live
`.github/workflows/` is untouched by this prep) contains, after the
exe build step:

- A notice step when no signing secrets exist: the release stays
  unsigned, exactly as today.
- **Path A -- SSL.com eSigner**, runs only if all of `ES_USERNAME`,
  `ES_PASSWORD`, `ES_CREDENTIAL_ID`, `ES_TOTP_SECRET` secrets exist.
  Before first real use, pin `sslcom/actions-codesigner` to a full
  commit SHA you have reviewed (the template uses the `@develop`
  ref from SSL.com's own guide and says so in a comment).
- **Path B -- Azure Artifact Signing**, runs only if all of
  `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`,
  `AZURE_SIGNING_ENDPOINT`, `AZURE_SIGNING_ACCOUNT`,
  `AZURE_CERT_PROFILE` secrets exist. Auth is OIDC federated
  credentials (no stored client secret); the Entra app also needs
  a federated credential trusting this repo and the Artifact
  Signing Certificate Profile Signer role on the signing account.
- A verify step: if signing secrets were set but
  `Get-AuthenticodeSignature` is not `Valid`, the release **fails**
  rather than publishing half-signed. It re-runs `--self-test` and
  regenerates `WinTune.exe.sha256` last, so the published checksum
  always matches the published (signed) bytes.

Pick **one** path: set only that path's secrets. Setting both would
sign twice and waste signatures. For the Certum/manual route no
workflow change is needed: download the draft exe, sign it locally
with SimplySign, regenerate the checksum, re-upload both files to
the draft, then publish -- and say "signed" in the release notes
only for releases where that actually happened.

Secret hygiene: values go in repo Settings -> Secrets and variables
-> Actions only, never in the repo, issues, or chat. The eSigner
TOTP secret is a signing credential -- treat it like a password,
use a dedicated SSL.com automation account if possible, and rotate
on any suspicion.

## Sources (accessed 2026-12-22)

- Microsoft, code signing options for Windows developers (Azure
  ~$9.99/month, eligibility, OV $150-300/yr guide price, EV no
  longer bypasses SmartScreen since 2024):
  <https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options>
- Azure Artifact Signing pricing/eligibility summaries checked
  against Microsoft docs (Basic $9.99/month, 5,000 signatures;
  individuals US/Canada; organisation country list without India;
  reputation takes weeks/hundreds of installs, no exact threshold):
  <https://licenseseat.com/azure-trusted-signing> (checked
  2026-11-17) and
  <https://my-ssl.com/learn/azure-trusted-signing-vs-code-signing-certificate>
  (updated 2026-11-14)
- OV/EV list prices across CAs (checked 2026-12-04; SSL.com OV/IV
  $129/yr, EV $349/yr, YubiKey $379, eSigner from $180/yr; Certum
  Standard cloud EUR 209/yr, EV EUR 379/yr; DigiCert/GlobalSign/
  Sectigo higher):
  <https://my-ssl.com/learn/code-signing-certificate-price> and
  <https://onesign.global/blog/industry-news/code-signing-certificate-prices-2026/>
  (checked October 2026)
- Certum Open Source terms (individuals, public non-commercial
  project, "Open Source Developer" subject, cloud from EUR 49,
  SimplySign mobile authorisation, 5,000 signatures/month):
  <https://my-ssl.com/learn/open-source-code-signing-certificate>
  (as of 2026-11-24)
- SSL.com eSigner CI/CD (GitHub Actions inputs, TOTP automation,
  Tier 1 IV/OV $180/year for 240 signings):
  <https://www.ssl.com/how-to/cloud-code-signing-integration-with-github-actions/>,
  <https://www.ssl.com/guide/esigner-vs-hardware-token/>,
  <https://www.ssl.com/how-to/automate-esigner-ev-code-signing/>
- Azure signing in GitHub Actions (artifact-signing-action inputs,
  OIDC login, timestamp server):
  <https://licenseseat.com/azure-trusted-signing>
