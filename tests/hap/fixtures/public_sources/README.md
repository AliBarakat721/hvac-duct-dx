# Public HAP fixture sources

These text fixtures were extracted with `pdftotext -layout` from publicly
posted Carrier example reports on 2026-12-10. They are included to exercise
report text layouts from HAP 4.1, HAP 5.0, and HAP 6.0. The repository does not
redistribute the source PDFs.

| Fixture | HAP generation | Source report | Coverage | Notes |
| --- | --- | --- | --- | --- |
| `hap_v4_1_air_system_sizing.txt` | 4.1 | [Carrier Air System Sizing Summary](https://www.shareddocs.com/hvac/docs/1004/Public/0C/E20S-AIRSYSSIZINGSUMM.pdf) | Air-system cooling, preheat, fan, ventilation | One-page native PDF text extraction. Fan static is 3.00 in. wg and is retained as an out-of-range validation case. |
| `hap_v5_0_zone_sizing.txt` | 5.0 | [Carrier Zone Sizing Summary](https://www.shareddocs.com/hvac/docs/1004/Public/0E/E20S-ZONESIZINGSUMM.pdf) | Zone-terminal, zone-peak, and space tables | Contains two report families and repeated pages. It is a source-layout fixture; the current system parser does not claim full HAP 5.0 zone-table support. |
| `hap_v6_0_example_problem_reports.txt` | 6.0 | [Carrier Example Problem Reports](https://www.sejongenm.co.kr/data/engine1/HAP600-Example-Problem-Reports.pdf) | Multi-page design-load and energy reports | Full text extraction from the public example-report bundle. |
| `hap_v6_0_air_system_sizing.txt` | 6.0 | Same HAP 6.0 source, pages 1-2 of the first design-load report | Air-system cooling, preheat, fan, ventilation | Bounded parser golden fixture extracted from the first Air System Sizing Summary. |

The source PDF SHA-256 digests at extraction time were:

- HAP 4.1: `d1f6da40656a8a16a026e8c6a87fc0059a2d108dac0b8835466b2da8241716ed`
- HAP 5.0: `f9ad62ea9eeda8d909d1068da2f360e2a2ae7fd44681cbb53b552c37731b97ee`
- HAP 6.0: `3c8c72b82f71a29ed73a68b0e163c3fb07aa40912efd1ac8dc183941657c4f2e`

The PDFs are public Carrier example/documentation reports. They contain
example project names and locations rather than customer records. These
fixtures are text-only derivatives for parser regression testing; they do not
establish PDF-native extraction, OCR, or RTF compatibility. The PDF extractor
must be tested separately with the original PDF when that capability is under
review.
