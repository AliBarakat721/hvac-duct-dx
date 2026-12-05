# Phase 0 — Architecture Audit (HVAC Duct DX)

**المستودع:** `AliBarakat721/hvac-duct-dx` · commit `0188ed1` (merge PR #16) · 2026-12-05
**طبيعة العمل:** قراءة وتشغيل اختبارات فقط. لم يتم تعديل أي كود في المستودع.

---

## 1. الخلاصة

1. المشروع فيه محركات هندسية كويسة ومختبرة بشكل منفصل (Duct network / fitting / fan / diffuser screening / CAD)، لكن الربط بينها يمر عبر `main.py` فقط، والـ Duct و CAD **لا يستوردان أي شيء** من Equipment أو Diffuser أو الـ cart.
2. الكتالوجات الثلاثة (QDMT / Miraco / Rooftop) مكتوبة كقائمة ثابتة في الـ UI (`App.CATALOGS`) ومنطق الاختيار نفسه (`_search_family`، 310 سطر) جوه class الـ UI. يعني Phase 1 محتاج خطوة تمهيدية: فصل محرك الاختيار عن الـ UI.
3. قاعدة البيانات لا تطابق الـ workbook الموجود في الـ repo (hash مختلف) — والمقارنة بين الاتجاهين بتدي نتايج متعاكسة، ومينفعش نحسمها من غير ملف الكتالوج الأصلي (PDF) وهو غير موجود في الـ repo.
4. فيه نموذجين منفصلين للغرفة: `cad_room_data` داخل الـ cart (Room Designer) و `room_assignments` داخل صفحة CAD.
5. خط الأساس للاختبارات: **276 اختبار، 274 ناجح، 2 فاشل** (واحد خلل حقيقي، والتاني بيئة). `ruff` نظيف.

---

## 2. Architecture Map الحالي

### 2.1 الطبقات

| الطبقة | الملفات | الحجم (سطر) | ملاحظات |
|---|---|---|---|
| UI | `main.py`, `ui_shell.py` | 4,994 / 2,440 | `class App` فيه 98 method. أكبر method: `_calculate_current_diffuser_sync` (588 سطر) |
| HAP (مستخدم) | `hap_parser.py`, `extractors.py`, `manual_input.py` | 411 / – / 411 | يرجّع 5 قيم فقط: total, sensible, cfm, heating, esp |
| HAP (غير مستخدم) | `hap/` (7 ملفات) | 590 | Zones / Spaces / validation. مستورد من الاختبارات فقط |
| Equipment data | `build_db.py`, `miraco_loader.py`, `rooftop_loader.py`, `update_718_catalog.py`, `report_builder.py` | – / – / – / – / 1,236 | SQLite واحدة بـ 3 مجموعات جداول (prefix) |
| Diffuser | `diffuser_calculator.py`, `catalog_data.py`, `diffuser_catalog_records.py`, `placement_engine.py` (+adapter), `room_designer.py`, `room_geometry.py`, `diffuser_report.py`, `diffuser_cli.py` | 2,811 / 492 / 389 / 1,561 / 1,965 | الكتالوج = جداول Python ثابتة (Al-Andalosia) |
| Duct engine | `duct_design/{engine, orchestrator, reporting}.py`, `network/`, `fitting/`, `fan/` | network: 1,442 | `qt_page.py` (485) بيشتغل من JSON يكتبه المستخدم |
| CAD | `duct_design/cad/` | 1,142 | DXF فقط |
| Persistence | `project_persistence.py` | 553 | schema `duct-dx-project` v1–v6 |

### 2.2 الاعتماديات الفعلية (من AST للـ imports)

```
main                     -> airflow_utils, app_meta, diffuser_calculator, diffuser_report, exporters,
                            extractors, hap_parser, manual_input, placement_engine, project_persistence,
                            report_builder, room_designer, room_geometry, ui_shell
ui_shell                 -> airflow_utils, app_meta, diffuser_calculator, duct_design, exporters,
                            extractors, room_geometry
duct_design              -> exporters, room_geometry          <-- لا airflow_utils ولا diffuser_* ولا cart
report_builder           -> airflow_utils, app_meta           <-- لا duct_design
project_persistence      -> airflow_utils, placement_engine, room_geometry
hap                      -> extractors                        <-- لا أحد من التطبيق بيستورده
diffuser_calculator      -> catalog_data, placement_engine, placement_engine_adapter, room_geometry
```

ملاحظات:
- `ui_shell.py` هو الوحيد اللي بيعرف `duct_design`، و`main.py` بيتعامل معاه عبر `to_project_data()` / `restore_project_data()` فقط (`main.py:855`, `908`, `930`).
- `duct_design/duct_design_page_fixed.py` (والـ class `DuctDesignPageFixed`) غير مستخدمة في التطبيق، وتعليقها يقول إن الـ repo ملوش duct engine (قديم ومضلل).

### 2.3 مصادر البيانات

| المجال | المصدر | التخزين وقت التشغيل | تتبع الـ hash |
|---|---|---|---|
| QDMT | `data/Ceiling Concealed Ducted Split Systems.xlsx` | `hvac_equipment.sqlite` (بدون prefix) | مسجل في `_metadata` — **لا يطابق الملف الحالي** |
| Miraco | `data/Carrier_Miraco_HVAC_Selection_Database_v3.xlsx` | جداول `miraco_*` | مسجل |
| Rooftop | 3 ملفات xlsx (50TFF / 50TJ / 50TJS) | جداول `rooftop_*` | **غير مسجل** (`_metadata` فيه `rooftop_loaded=1` فقط) |
| Override | `data/manual_unit_overrides.json` | موديل `53QDMT30-708` (موجود في DB فقط) | – |
| Diffuser | `diffuser.pdf` (غير موجود في الـ repo) → `extracted/catalog_diffuser.txt` | جداول Python في `catalog_data.py` | – |
| المشروع | – | ملف `.ductdx` (JSON) | – |

نسختان متطابقتان (نفس الـ SHA) من قاعدة البيانات: `hvac_equipment.sqlite` و `hap/resources/hvac_equipment.sqlite`.

---

## 3. مصفوفة الربط الحالية

| الرابط | الحالة | الدليل |
|---|---|---|
| HAP (legacy) → حقول الاختيار | متصل (5 قيم + floor area) | `main.py:26`, `main.py:3255` |
| HAP المنظّم (zones/spaces) → أي جزء | **غير متصل** | لا import من التطبيق |
| Selection → Cart | متصل | `main.py:2335` |
| Cart → Diffuser (CFM) | متصل لوحدة تخدم غرفة واحدة | `airflow_utils.py:62-67` |
| وحدة تخدم عدة غرف | **غير قابل للتشغيل من الـ UI** — `room_airflow_allocations` بتتقرا فقط ولا حد بيكتبها، و`equipment_served_systems` دايمًا `[name]` | `airflow_utils.py:45-60`, `main.py:2360`, `2527` |
| استبدال الوحدة | **بيمسح** `diffuser_selection`, `cad_room_data`, `vcd_*`, `return_cfm` بدون تحذير | `main.py:2335`, `2502` |
| Diffuser → Duct | **غير متصل** | import graph |
| Selection / ESP → Duct | **غير متصل** | import graph |
| Duct ← قيم افتراضية | ثابتة (1000 + 1500 CFM) | `duct_design/qt_page.py:371-390` |
| CAD ← `equipment_allocations` | بتتقرا من mapping JSON يدوي؛ مفيش كود بيكتبها | `cad/qt_page.py:427-455` |
| الغرفة | نموذجان: `cad_room_data` (cart) و `room_assignments` (CAD page) | `main.py:4691`, `cad/qt_page.py:418` |
| Persistence | Duct و CAD محفوظين ✓ — `equipment_allocations` ✗ — `catalog_id` ✗ (فقط label و prefix كحقول غير مُتحقَّق منها) | `main.py:855`, `project_persistence.py:258` |
| Reports | Diffuser في Word/Excel ✓ — Duct بتقرير منفصل — لا تقرير موحد | `main.py:2920`, `3180` |

---

## 4. جرد الـ Hardcoding (مرتبط بـ Phase 1 / 3 / 4)

- قائمة الكتالوجات ثابتة: `App.CATALOGS` (`main.py:663-668`).
- منطق الاختيار داخل الـ UI: `App._search_family` (`main.py:1541`) بيبني أسماء الجداول من الـ prefix بـ f-string.
- `report_builder.load_model_data` بيجرب `('', 'miraco_', 'rooftop_')` كـ fallback (`report_builder.py:314`, `618`)، وفيه فرع `is_miraco` (`:353`) و`ROOFTOP_KEY_FEATURES` (`:549`).
- أسطر فيها اسم شركة أو موديل أو ملف xlsx أو `table_prefix` (عدد الأسطر): `build_db.py` 150، `report_builder.py` 64، `miraco_loader.py` 40، `rooftop_loader.py` 26، `main.py` 24.
- الـ schema مش موحد: جداول إضافية `miraco_electrical_spec` و`rooftop_electrical_spec` بدون مقابل في QDMT.
- Diffuser: كتالوج واحد (`SUPPLY_CATALOG = ANDALOSIA_SUPPLY_CCD`، `diffuser_calculator.py:733`). الملف `diffuser_catalog_records.py` طبقة records منظّمة وتصلح كنقطة بداية للـ registry.
- حسابات هندسية داخل الـ UI: قليلة (جمع الصوت اللوغاريتمي `main.py:2497`، وحجم غرفة افتراضي من المساحة `main.py:3550`). المشكلة الأكبر هي الـ methods الضخمة اللي بتخلط الـ UI بنداءات المحرك.

---

## 5. Baseline Test Report

**البيئة:** Python 3.13.18 (المشروع يدعم 3.11 و3.12)، PySide6 بوضع offscreen. نتيجة الـ CI على GitHub غير مقروءة من هذه الجلسة.

| النتيجة | العدد |
|---|---|
| تم جمعها | 276 |
| ناجحة | 274 |
| فاشلة | 2 |
| `ruff check .` | نظيف |

**الفشل:**

| الاختبار | السبب | النوع |
|---|---|---|
| `tests/test_catalog_718.py::test_718_equipment_record_matches_catalog_page_10` | الـ workbook فيه `3/8”` و`910 / 730 / 645`، والاختبار (وقاعدة البيانات) عندهم `3/8` و`910` | خلل بيانات حقيقي |
| `tests/test_release_contracts.py::test_built_distributions_include_all_packages_and_runtime_data` | الحزمة `build` غير مثبتة في البيئة | بيئة (ليس خللًا في الـ repo) |

**توزيع الاختبارات حسب المجال:**

| المجال | العدد |
|---|---|
| Catalog / DB / packaging | 15 |
| HAP | 9 |
| Airflow + Diffuser + ASHRAE screening | 87 |
| Duct engines (network, critical path, fitting, fan, phase7/8) | 114 |
| Duct UI / page_fixed | 10 |
| CAD | 18 |
| App smoke / runtime / threads | 23 |

**فجوات التغطية (حسب أسماء الملفات والـ grep):**
- لا يوجد أي اختبار يلمس `_add_to_selection` أو `_combine_units` (استبدال الوحدة).
- لا يوجد اختبار من HAP لحد الـ cart غير `test_g01_loads_and_search_does_not_raise`.
- لا يوجد اختبار لـ Duct بيستقبل بيانات معدات (غير ممكن حاليًا).
- سكربتات `tests/runtime_app_roundtrip.py` و`runtime_rt03_rt04_roundtrip.py` ليست جزءًا من `pytest`، ولم أعد تشغيلها.

**حالة سيناريوهات RT-01…RT-08 كما في توثيق الـ repo** (`docs/RUNTIME_INTEGRATION_VERIFICATION_RECOVERY.md`): RT-02 و RT-06 PASS، الباقي NOT VERIFIED. هذا نقل من التوثيق وليس نتيجة تشغيل مني.

---

## 6. ملاحظات على الخطة بعد الـ audit

1. **Phase 1a مطلوبة قبل Phase 1:** فصل استعلام الاختيار من `App._search_family` إلى وحدة engine قابلة للاختبار بدون Qt، مع اختبارات characterization تثبت إن النتائج الحالية لا تتغير. بدونها مفيش طريقة نختبر الـ Registry غير من خلال الـ UI.
2. **ترحيل المشاريع القديمة:** ملفات `.ductdx` بتخزن `catalog` (label) و`table_prefix`. لازم mapping من الاتنين إلى `catalog_id` جديد، وإلا مشاريع قديمة هتفقد مرجعها للكتالوج.
3. **تعارض 718 بين الـ workbook والـ DB:**
   - `53QDMT30-718`: تم تحديث صف الـ workbook من صفحة 10 عبر `update_718_catalog.py` ليتطابق مع القيم المصححة في الـ DB؛ ما زالت سجلات الموديلات الأخرى أدناه بحاجة إلى حسم من المصدر.
   - `53QDMT12/18/24-718`: العكس — الـ workbook فيه الأنابيب والـ nominal airflow والصوت، والـ DB فيها NULL.
   - الـ airflow points (اللي بتغذي الـ Diffuser) متطابقة: 210 صف + 1 override.
   - الحسم محتاج ملف الكتالوج الأصلي (PDF) أو قرار منك لكل حقل.
4. **توحيد نموذج الغرفة** (`cad_room_data` مقابل `room_assignments`) لازم يتم قبل ربط الـ Duct بالـ CAD، ويدخل في Room Matching (Phase 2 / 6).
5. **Rooftop** لازم يدخل في تتبع الـ hash/provenance زي الباقي.
6. **تنظيف:** حذف أو إعادة تسمية `duct_design_page_fixed.py` وتصحيح تعليقه، وتصحيح التعليق في `cad/qt_page.py:427` اللي بيقول إن الـ persistence بيخزن `equipment_allocations` وهو غير صحيح.

---

## 7. اقتراح تقسيم Phase 1

| الخطوة | المحتوى | معيار القبول |
|---|---|---|
| 1a | اختبارات characterization + فصل محرك الاختيار من الـ UI | نفس النتائج بالظبط على الكتالوجات الحالية |
| 1b | جدول Import History + فحص الـ hash عند التشغيل (يشمل Rooftop) + تحذير ظاهر لو DB لا تطابق المصدر | اختبار Hash Mismatch |
| 1c | حسم بيانات 718 (يحتاج PDF) + اختبارات regression لـ 30/12/18/24-718 | `test_catalog_718` ينجح، وإعادة بناء DB من المصدر تعطي نفس البيانات |
| 1d | Catalog Registry + Standard Schema + Import Engine، مع adapters للكتالوجات الثلاثة الحالية (prefix → `catalog_id`) | إضافة كتالوج تجريبي رابع بدون تعديل كود |

كتالوج الـ Diffuser (البند 4.4 في الخطة) يتأجل لما يخلص Phase 1.

---

## 8. قرارات مطلوبة

1. هل عندك ملف الكتالوج الأصلي (PDF) لـ QDMT، خصوصًا صفحة 10، عشان نحسم بيانات 718؟
2. نبدأ بـ Phase 1a؟
