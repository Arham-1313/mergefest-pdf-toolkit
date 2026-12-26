# Trusted root certificates

The roots of the Controller of Certifying Authorities (CCA), which licenses the authorities
that issue Indian digital signature certificates. Downloaded on 25 December 2026 from the
CCA's [root certificate page](https://cca.gov.in/root_certificate.html) and saved as PEM.
Compare the fingerprints with the CCA's before relying on them.

| File | Name | Valid | SHA-256 fingerprint | Source |
|---|---|---|---|---|
| `cca-india-2022.pem` | CCA India 2022 | 2022-02-02 to 2042-02-02 | `9a3fd3176798e842ddcb12c262f11cfacca70a8b84c6ea6fda30842a95a94cd8` | <https://cca.gov.in/cca/sites/default/files/files/CCAIndia2022.cer> |
| `cca-india-2014.pem` | CCA India 2014 | 2014-03-05 to 2024-03-05 | `60109bc6c38328598a112c7a25e38b0f23e5a7511cb815fb64e0c4ff05db7df7` | <https://cca.gov.in/cca/sites/default/files/files/CCAIndia2014.cer> |

The 2014 root has expired. It stays so that notices signed while it was valid can still be
checked. To use other roots, set `PDF_TOOLKIT_TRUSTED_ROOTS`.
