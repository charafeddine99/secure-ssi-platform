# Global legal compliance matrix (draft for legal review)

Status: **draft prepared by the engineering team, not legal advice.** No lawyer has reviewed it. Every row marked
`LEGAL_REVIEW` must be confirmed by qualified counsel in that jurisdiction before launch there. Sources were
checked on **2026-12-10**; laws in this area change often, so recheck each source before relying on it.

## 1. What the platform actually processes

| Data | Where | Purpose | Kept |
|---|---|---|---|
| Camera frames (max. 4 JPEG frames per check) | Browser → API gateway → biometric-service, in memory | Face detection, liveness (random head-pose challenge), template computation | Not stored; discarded after the request |
| Face template (128-dimension SFace embedding) | biometric-service MongoDB, AES-256-GCM, bound to user, version and model | One-to-one check that the person behind a **recovery request** is the enrolled holder | Until withdrawal; automatically deleted after 730 days unused (`BIOMETRIC_RETENTION_DAYS`) |
| Consent event (version, SHA-256 of the consent text, time) | biometric-service MongoDB | Proof of explicit consent | With the enrolment record (retention to be set by counsel) |
| Check result (pass/fail, score bucket, signed single-use ticket) | biometric-service → recovery-service | Removes the extra waiting period of a guardian-approved recovery | Recovery case record |
| Account, wallet, DID, credentials, audit events, security telemetry | identity, recovery, fraud services | SSI wallet, issuance, verification, security | See retention policy draft |

Design facts relevant to every regime below (verified in code on 2026-12-10):

- **Verification only (1:1), never identification (1:N).** The template is compared only with the same user's
  enrolled template, and only during that user's own recovery request.
- **Optional, never decisive.** Without enrolment, after withdrawal or if the service is down, recovery still
  works through guardians with a longer time lock. A face check never approves anything by itself.
- **Server-side decision.** The browser cannot report a pass; the result is a signed ticket the recovery service
  checks.
- **Withdrawal deletes the template at once** (`DELETE /api/v1/biometric/enrollment`).
- **Not production-enabled by default.** With `BIOMETRIC_ENVIRONMENT=production` the biometric service refuses to
  start without `BIOMETRIC_DPIA_REFERENCE` and `BIOMETRIC_PAD_EVALUATION_REFERENCE`; the face check is behind the
  `biometric` Compose profile and `BIOMETRIC_ENABLED`.
- Frames are processed on the server, not on the device. This matters for the EDPB view on storage location (EU row).

## 2. Matrix

Legend: **A** = applies if the platform offers the service to people in that territory (each regime has its own
territorial test); **Status** is what the team can do now versus what counsel must decide.

| Regime | Territorial / personal scope (short) | How face templates are classified | Lawful basis for this use | Key duties that hit this platform | Status |
|---|---|---|---|---|---|
| **EU GDPR** (Reg. 2016/679) | Establishment in the EU, or offering services to / monitoring people in the EU (Art. 3) | Special category when processed "for the purpose of uniquely identifying a natural person" (Art. 9(1)); 1:1 verification is generally treated as within this | Art. 6 basis **and** an Art. 9(2) condition; explicit consent (Art. 9(2)(a)) is the realistic one here; must be freely given, so a non-biometric alternative is needed (the guardian path exists) | DPIA (Art. 35), privacy by design (Art. 25), records (Art. 30), processor terms (Art. 28), transfers (Ch. V), breach notice 72 h (Art. 33), data-subject rights (Arts. 15–22) | DPIA draft prepared; `LEGAL_REVIEW` |
| **EDPB Opinion 11/2024** (airports) | Guidance, not law | Same | Says individuals should keep maximum control; only storage "in the hands of the individual" was found compatible in that scenario | Platform stores encrypted templates centrally: counsel must assess whether on-device storage is needed | `LEGAL_REVIEW` (design question) |
| **EU AI Act** (Reg. 2024/1689) | Providers and deployers placing on / using in the EU market | Art. 3(36) "biometric verification" = 1:1 confirmation of a claimed identity | Annex III 1(a) excludes from high-risk "biometric verification the sole purpose of which is to confirm that a specific natural person is the person he or she claims to be" | Likely **not high-risk** as built (1:1, active participation); Art. 50 transparency and GDPR still apply. Annex III high-risk dates: the Digital Omnibus political deal moves them to 2 Dec 2027; formal adoption to be confirmed | `LEGAL_REVIEW` (classification sign-off) |
| **UK GDPR + DPA 2018** | Establishment in the UK or targeting UK residents | Special category when used to uniquely identify (ICO biometric recognition guidance, Feb 2024) | ICO: explicit consent is likely the only valid condition in most cases; offer an alternative | DPIA required for biometric recognition; ICO guidance on accuracy and bias testing | `LEGAL_REVIEW` |
| **Türkiye KVKK** (Law 6698, Art. 6 as amended by Law 7499, 2024) | Processing in Türkiye or of people in Türkiye | Biometric data is special category (Art. 6(1)) | Explicit consent (Art. 6(3)(a)) or another listed ground; the 2024 amendment widened the grounds | VERBİS registration (unless exempt), explicit-consent and information texts, Board guideline on special categories (2025), cross-border transfer rules (amended Art. 9) | Consent text exists (TR/EN); `LEGAL_REVIEW` |
| **US – Illinois BIPA** (740 ILCS 14) | Private entities collecting biometric identifiers of people in Illinois | "Biometric identifier" includes face geometry scans | **Written release** before collection; electronic signature counts after SB 2979 (2024) | Public retention and destruction policy (§15(a)), no sale/profit (§15(c)), private right of action; SB 2979 limits repeated collection by the same method to one recovery | `LEGAL_REVIEW`; high litigation risk |
| **US – Texas CUBI** (Bus. & Com. Code §503.001) | Capturing biometric identifiers for a commercial purpose | Face geometry | Inform and obtain consent before capture | Destroy within a reasonable time, at the latest one year after the purpose ends; AG enforcement | Not re-verified on 2026-12-10; `LEGAL_REVIEW` |
| **US – Washington** (RCW 19.375; My Health My Data Act, RCW 19.373) | Enrolment of biometric identifiers for a commercial purpose; MHMDA covers consumer health data incl. biometric | Biometric identifiers; MHMDA treats biometric data as consumer health data | Notice and consent; MHMDA needs separate consent and has a private right of action | Retention limits, no sale without consent | Not re-verified on 2026-12-10; `LEGAL_REVIEW` |
| **US – Colorado** (CPA + HB24-1130, C.R.S. 6-1-1314) | Any controller processing biometric identifiers of Colorado residents, regardless of CPA thresholds | Biometric identifiers and biometric data | Consent for sensitive data under the CPA | Written policy with retention schedule and deletion timeframes; effective 1 July 2025; AG/DA enforcement only | `LEGAL_REVIEW` |
| **US – California CCPA/CPRA** | Businesses meeting CCPA thresholds | Biometric information processed to identify is sensitive personal information | Notice at collection; right to limit use of sensitive PI | New CPPA regulations (effective 1 Jan 2026) require **risk assessments** for processing to train or use biometric/identity-verification technology (existing processing: by 31 Dec 2027) | `LEGAL_REVIEW` (threshold check first) |
| **Brazil LGPD** (Law 13.709) | Processing in Brazil, of people in Brazil, or to offer services there | Biometric data is sensitive (Art. 5 II) | Art. 11: specific and highlighted consent, or e.g. fraud prevention and security in identification/authentication (Art. 11 II g) | ANPD biometric consultation (June–Aug 2025) has not produced a final rule as of the check date; RIPD (impact report) on request | `LEGAL_REVIEW` |
| **India DPDP Act 2023 + DPDP Rules 2025** | Digital personal data processed in India, or outside India for offering goods/services there | No separate sensitive category in the Act | Consent (or legitimate uses); notice in clear language | Rules notified 13–14 Nov 2025; main obligations (Rules 3, 5–16, 22, 23) apply 18 months later (about May 2027); verifiable parental consent for children; breach notice to the Board and users | `LEGAL_REVIEW` |
| **China PIPL + Facial Recognition Security Measures** (CAC/MPS, in force 1 June 2025) | Processing facial information in China | Facial information is sensitive personal information (PIPL Art. 28) | Separate consent (PIPL Art. 29); a non-facial alternative must be offered | Personal information protection impact assessment; filing with provincial CAC once 100,000 people are stored; data localisation and export rules | Not targeted now; `LEGAL_REVIEW` before any China launch |
| **Children** (all regimes) | — | — | Most regimes need parental consent below a set age (GDPR Art. 8: 13–16 by member state; DPDP: under 18; COPPA: under 13 in the US) | The platform has **no age gate** today; biometric enrolment for minors should be blocked until counsel decides | `OWNER_APPROVAL` + `LEGAL_REVIEW` |

## 3. Findings from this review that need action

1. **Consent text names only KVKK.** The text shown before enrolment cites Article 6 of Law 6698 only. For global
   use it needs jurisdiction-neutral wording plus per-market notices. Changing it changes its SHA-256, so existing
   enrolments will be asked to re-consent (the code already does this). A draft is in
   `GLOBAL_BIOMETRIC_DPIA_DRAFT.md` §7. `LEGAL_REVIEW`.
2. **No age gate before biometric enrolment.** `OWNER_APPROVAL` (product decision) + `LEGAL_REVIEW`.
3. **Central template storage vs. on-device storage** (EDPB Opinion 11/2024). Design option exists (store the
   sealed template in the wallet backup and send it with each check), not built. `LEGAL_REVIEW` decides.
4. **BIPA written release and public retention policy.** A public policy page is needed before any Illinois user
   enrols. Draft retention text: `GLOBAL_BIOMETRIC_DPIA_DRAFT.md` §5.
5. **Processor/sub-processor list.** Today all processing is self-hosted; any hosting, e-mail or KMS provider
   chosen later becomes a processor and must be added to the inventory (`GLOBAL_BIOMETRIC_DPIA_DRAFT.md` §6).

## 4. Sources (checked 2026-12-10)

- GDPR text: <https://eur-lex.europa.eu/eli/reg/2016/679/oj>
- EU AI Act, Art. 3 and Annex III (AI Act Service Desk): <https://ai-act-service-desk.ec.europa.eu/en/ai-act/article-3>,
  <https://ai-act-service-desk.ec.europa.eu/en/ai-act/annex-3>
- Digital Omnibus timing (EP briefing): <https://www.europarl.europa.eu/RegData/etudes/BRIE/2026/782651/EPRS_BRI%282026%29782651_EN.pdf>;
  political deal summary: <https://www.whitecase.com/insight-alert/eu-agrees-digital-omnibus-deal-simplify-ai-rules>
- EDPB Opinion 11/2024: <https://www.edpb.europa.eu/system/files/2024-05/edpb_opinion_202411_facialrecognitionairports_en.pdf>
- ICO biometric recognition guidance: <https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/lawful-basis/biometric-data-guidance-biometric-recognition/>
- KVKK consolidated text: <https://www.mevzuat.gov.tr/mevzuatmetin/1.5.6698.pdf>; amendment commentary:
  <https://cms.law/en/tur/legal-updates/legislative-amendments-and-compliance-guide-on-the-processing-of-sensitive-personal-data>
- Illinois BIPA: <https://www.ilga.gov/legislation/ilcs/ilcs3.asp?ActID=3004>; SB 2979 summary:
  <https://www.kslaw.com/Insights/Articles/illinois-bipa-reform-takes-effect>
- Texas Bus. & Com. Code §503.001: <https://statutes.capitol.texas.gov/Docs/BC/htm/BC.503.htm>
- Washington RCW 19.375: <https://app.leg.wa.gov/RCW/default.aspx?cite=19.375>; RCW 19.373: <https://app.leg.wa.gov/RCW/default.aspx?cite=19.373>
- Colorado HB24-1130: <https://leg.colorado.gov/bills/HB24-1130>
- California CPPA regulations: <https://cppa.ca.gov/regulations/ccpa_updates.html>
- Brazil LGPD: <https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm>; ANPD biometric consultation:
  <https://www.gov.br/participamaisbrasil/ts-dados-biometricos>
- India DPDP Rules 2025 (PIB): <https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf>
- China facial recognition measures (CSET translation): <https://cset.georgetown.edu/publication/china-facial-recognition-security-measures/>

Rows marked "not re-verified" cite the statute location only; the summary there is from general knowledge and
must be checked by counsel.
