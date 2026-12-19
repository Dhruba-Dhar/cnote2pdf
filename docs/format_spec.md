# CollaNote (`.cnote` / `.cpage`) Format Discovery Log

> **Policy:** Only record empirically verified facts in the **Verified** sections. Keep unconfirmed assumptions in **Hypotheses** until tested against real sample files.

---

## 1. Container & Archive Structure

### Verified (`shear_strength_.cnote.zip`, `Sample_template_7466.cnote`, `Sample_text_8526_(1).cnote`, `Sample_PIf_2_7198.cnote`)
- **Top-level `.cnote` and `.cnote.zip`:** Both are standard ZIP archives (`PK\x03\x04`) with identical internal structure:
  - `note without pdf.cnote` — UTF-8 JSON note metadata.
  - `0.cpage`, `1.cpage`, ... — UTF-8 JSON page files.
  - `0.pdf`, (`1.pdf`, ...) — Raw PDF files when the note has imported PDFs (`Sample_PIf_2_7198.cnote` has `0.pdf` = 1,140 B, `%PDF-1.3`).
- Note: `shear_strength_.cnote.zip` and `Direct_shear_Lateral_Earth_Pressure_.cnote.zip` were byte-identical (4,937,832 B).

---

## 2. Note Metadata (`note without pdf.cnote`)

### Verified Keys & Types
- `size`: `[1050, 1485]` (2-element array `[width, height]`, A4 aspect ratio).
- `id`: String (`"ZOLJKHGuh2R1XoYKWgfL"`).
- `name`: String (`"shear strength "`).
- `dateCreated`, `dateEdited`: Numbers (`811536235.850981`, `816095394.736347` — Apple `NSDate` seconds since 2001-01-01).
- `thumbnail`: Base64-encoded PNG (`iVBORw0KGgo...`, 11,508 chars) or JPEG (`/9j/4AAQ...`, 22,692 chars in `New_Note_2026-12-17_21-54-37`).
- `pages`: List (empty `[]` in this sample; pages are stored in `0.cpage`..`9.cpage`).
- `importedPdfDatas`: List (empty `[]` in this sample).
- `bookmarks`, `audios`, `favTools`, `_dkFavTools`, `isUsingCustomCover`, `isCollaborationActivated`, `rememberedScrollOffset`, `moddificationInfo` (`moddifiedDevice`, `savedDate`).

---

## 3. Page Files (`0.cpage` – `9.cpage`)

### Verified Keys & Types
Each `.cpage` is a UTF-8 JSON object with:
- `id`: String (10-char page ID, e.g., `"XnhkJUF2KE"`).
- `pdfPointer`: Optional Dict `{"pdfIndex": int, "pageIndex": int}` (verified in `Sample_PIf_2_7198.cnote`: `0.cpage` -> `{"pdfIndex":0,"pageIndex":0}`, `1.cpage` -> `{"pdfIndex":0,"pageIndex":1}`; omitted on non-PDF pages like `2.cpage`). Maps to `<pdfIndex>.pdf` in the archive root.
- `paperOrTemplate`: Optional String (verified in `Sample_template_7466.cnote`: `"Dark Blue Flower"` on `0.cpage`, `"Gray Grid S Bold"` on `1.cpage`). Omitted on plain white pages.
- `strokeCountBeforeSaving`: Integer (`0` to `453` in samples).
- `drawing`: Base64 string (88 chars -> 64 bytes across all 10 pages, starting with `77 72 64 f0 01 00 08 00`, `"wrd..."`).
- `_dkDrawing`: List of Base64 strings:
  - `[""]` on pages with `strokeCountBeforeSaving == 0` (`6.cpage`, `8.cpage`).
  - Single Base64 string (1,268 to 323,076 chars) on pages with strokes.
  - **Verified Protobuf Schema (`9.cpage`, 950 bytes, 2 strokes):**
    - Top-level repeated `f1` (bytes): **Stroke** message:
      - `f1` (string): 36-char Stroke UUID (e.g., `"B6477695-2BEC-4EE5-B54E-C6542BC60F5E"`).
      - `f2` (repeated, 24 bytes): **Point** message:
        - `f1` (float32): `x` coordinate in page space (`[0, size[0]]`).
        - `f2` (float32): `y` coordinate in page space (`[0, size[1]]`).
        - `f3` (float32): point width / pressure (`1.5` observed).
        - `f4` (double64): point timestamp.
      - `f3` (29 bytes): **Style / Tool** message:
        - `f1` (float32): base width (`1.5` to `50` observed).
        - `f2` (20 bytes): **Color** message (`f1`=R, `f2`=G, `f3`=B, `f4`=A as float32 in `[0, 1]`).
        - `f3` (varint): `inkType` — empirically verified brush behaviors (`Sample_PIf_2_0769.cnote`, `Sample_PIf_2_5688.cnote`):
          - `1`: standard ballpoint/pen.
          - `3`: dashed line pen; `4`: dotted line pen.
          - `5`, `27`: translucent highlighters (`alpha=0.8`).
          - `29`: flat-nib highlighter (stored with `alpha=1.0` in protobuf, rendered translucent with butt/flat caps).
          - `7`, `8`, `31`: soft/translucent watercolor, airbrush (`8`, wide per-point widths), and chalk (`31`) brushes.
          - `32`: variable-width calligraphy/fountain pen (`pt.width` varies along stroke).
          - `20`, `22`, `24`: gradient / rainbow procedural pens (no per-point color stored in protobuf).
          - `36`–`55` (e.g. `36`, `37`, `38`, `41`, `45`, `46`, `47`, `48`, `54`, `55`): decorative stamp/pattern brushes (hearts, stitches, leaves, stars, dolphins, flowers, butterflies, cats, lace) whose visual pattern is procedural in CollaNote rather than stored in protobuf.
      - `f4` (double64): stroke creation timestamp.
      - `f6` (varint), `f7` (varint): `0` observed.
- `attachments`: List of dicts, each with keys:
  - `id`: String (e.g., `"G3rpM"`, `"uLbVv"`).
  - `type`: String (`"image"` and `"text"` verified).
  - `bound`: `[[0, 0], [w_norm, h_norm]]` (normalized to `[0, 1]` page dimensions).
  - `center`: `[x_norm, y_norm]` (normalized to `[0, 1]` page dimensions).
  - `rotatedDegree`: Number (`0` observed).
  - `imageInData`: Base64 string (present on `"image"` attachments); decoded bytes start with `52 49 46 46` (`RIFF`, WebP image container).
  - `attStringData`: Base64 string; decoded bytes start with `bplist00` (`NSKeyedArchiver` binary plist).
    - On `"text"` attachments (`Sample_text_8526_(1).cnote`, 1,372–1,447 B), archives an `NSAttributedString` containing `NSString` text, `NSColor` (`UIColor` RGB/alpha or `UISystemColorName`), `NSParagraphStyle` (`NSAlignment`, `NSWritingDirection`), and `NSFont` (`UIFontName`, `NSFontSizeAttribute`, e.g., `ChalkboardSE-Light`, `Zapfino`).

---

## 4. Layering Order (Verified from CollaNote PDF Export)

From the CollaNote-exported PDF (*Direct shear Lateral strength*, 15 pages, e.g., pages 11, 14, 15):
1. **Bottom:** Page background / template / imported PDF.
2. **Middle:** `attachments` (embedded images, etc.).
3. **Top:** `_dkDrawing` ink and highlighter strokes (handwritten strokes render over embedded images).

---

## 5. Open Hypotheses (Next Samples Needed)

- [ ] **Template / background:** How are paper templates (lined, grid, Cornell, dark mode) encoded when present?
- [ ] **PDF-backed notes:** How is `importedPdfDatas` structured and how are `.cpage` entries mapped to PDF pages?
- [ ] **Text-only notes:** How are typed text boxes stored in `attachments` (`type` value and `attStringData` `NSAttributedString` plist decoding)?
- [ ] **`_dkDrawing` Protobuf schema:** Exact field mapping for stroke coordinates, timestamps, pressure/width, colors, and tool types (and whether `drawing` is a legacy PencilKit fallback).
- [ ] **Coordinate origin:** Confirm whether `center` / `bound` and `_dkDrawing` coordinates use top-left `(0, 0)` origin (UIKit/iOS) vs. bottom-left `(0, 0)` (PDF).
