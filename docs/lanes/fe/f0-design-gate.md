# F0 Mandatory Design & Web-Platform Gate (`IELTS AI Lab` · `overnight/fe`)

- **Gate Status:** `PASSED (Pre-Browser Implementation)` on `2026-12-07`
- **Base Commit (`origin/main`):** `f01dba49995254e49756b302c6425604c65174d4`
- **Consumed Backend SHA (`origin/overnight/be`):** `9ad3ccdf4bfb9934ebf2175da7d78929208dc4d0`
- **Canonical OpenAPI (`packages/contracts/openapi.json` SHA-256):** `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` (verified byte-for-byte against `packages/contracts/contract.lock`; read via `git show 9ad3ccdf4bfb9934ebf2175da7d78929208dc4d0:packages/contracts/openapi.json` into `apps/web/` without merging branches)

---

## 1. Visual Direction: Desk & Critique Sheet ("Bàn học kiêm phiếu nhận xét")

`IELTS AI Lab` serves 3 to 5 bilingual (Vietnamese/English) learners practicing IELTS **Speaking and Writing**. Every screen opens directly onto the learner's work without marketing hero banners, KPI stat widgets, decorative icons, or fake accuracy claims.

- **Writing Workspace:** Plain-text writing sheet occupies center stage (`<= 75ch` reading/editing measure), paired with clear task prompt (`Academic | General`, `Task 1 | Task 2`), mode (`Daily | Advanced | Mock`), word counter, elapsed/countdown timer, and honest autosave status (`đã lưu trên thiết bị`, `chưa đồng bộ`, `đã gửi`).
- **Assessment Critique Sheet:** Places the learner's original verbatim submission beside the 4 analytical criteria (`TR/TA, CC, LR, GRA` or `FC, LR, GRA, P`). Selecting a criterion quote highlights the exact Unicode code-point range in the submission via semantic `<mark>` text nodes and scrolls it into view (`scrollIntoView({ block: 'nearest' })`, zero smooth scroll). Each criterion includes a "Báo nhận xét sai / Report inaccurate feedback" action opening a native `<dialog>`.
- **Responsive Flow:**
  - Desktop (`>= 64em` / `1024px`, audited at `1440px`): Persistent left navigation rail + two-pane critique layout (submission sheet beside analytical feedback).
  - Tablet & Mobile (`768px`, `390px`, `320px` CSS px, and `200%` zoom): Navigation collapses into a single top bar (`< 12%` viewport height) with a native `<dialog>` drawer trigger; content stacks strictly in reading order: **Prompt -> Submission -> Evidence & Criteria -> Actions**, with zero horizontal overflow.
- **ThemeWagon `DropX Admin` Decisions:**
  - **Adopted (3):** (1) Left vertical route rail on desktop; (2) Collapsible mobile navigation drawer freeing 100% horizontal width for forms/text; (3) Structured single-column form groups and tabular history/admin filter bars.
  - **Rejected (3):** (1) Financial/SaaS KPI widgets and sparkline charts; (2) User avatars, notification badges, and demo metrics; (3) Multi-shade gray/blue palettes, card drop-shadows, and unverified template assets.

---

## 2. Three Authored Paint Tokens & Mathematically Verified WCAG AA Matrix

The entire application uses **strictly three authored paint tokens** plus `transparent` (`currentColor` inherits from these tokens). Gradients, `rgba()`/`hsla()` alpha overlays, `box-shadow`, and browser default `yellow`/`blue`/`gray` UA colors are strictly forbidden.

| Token | Hex | Relative Luminance ($L$) | Role in Light Mode (`data-theme="light"`) | Role in Dark Mode (`data-theme="dark"`) |
|---|---|---|---|---|
| `--paint-ink` | `#172B32` | `0.0214` | Primary text, input/dialog borders, active `<mark>` fill | Page & dialog surface background (inverted role) |
| `--paint-paper` | `#FAF8F1` | `0.9381` | Page & dialog surface background, text on dark fills | Primary text, borders, links, focus ring, primary CTA & `<mark>` fill |
| `--paint-accent` | `#115B57` | `0.0829` | Primary CTA fill, links & `:focus-visible` ring on `#FAF8F1` | Text inside `#FAF8F1` primary CTA & active `<mark>` ONLY |

### Verified Contrast Pairs (WCAG 2.1 AA >= 4.5:1 Text, >= 3.0:1 Non-Text)

| Foreground / Background Pair | Measured Ratio | Status & Mandatory Usage Rule |
|---|---|---|
| `#172B32` on `#FAF8F1` (and `#FAF8F1` on `#172B32`) | **13.84 : 1** | **PASS (AAA)** - Body copy, headings, microtext, borders, Dark-mode links (with `underline`), and Dark-mode `:focus-visible` outline (`2px solid #FAF8F1`). |
| `#115B57` on `#FAF8F1` (and `#FAF8F1` on `#115B57`) | **7.44 : 1** | **PASS (AAA)** - Light-mode links (with `underline`), Light-mode `:focus-visible` outline (`2px solid #115B57`), Light-mode primary CTA (`bg #115B57 / text #FAF8F1`), and Dark-mode primary CTA & `<mark>` (`bg #FAF8F1 / text #115B57`, yielding `7.44:1` internal text contrast and `13.84:1` boundary contrast against `#172B32`). |
| `#115B57` on `#172B32` (or `#172B32` on `#115B57`) | **1.86 : 1** | **FORBIDDEN PAIR** - NEVER place `#115B57` text, borders, or focus outlines directly on `#172B32`. |

---

## 3. Bilingual Typography & Anti-Slop CSS Lock

- **Safe Vietnamese Font Stack (Zero Banned Fonts, Zero Runtime Font Network Calls):**
  `font-family: "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans", sans-serif;`
- **Banned Families Everywhere (HTML, CSS, Inputs, Timers, SVG `<text>`, JSON/`<code>`/`<pre>`):**
  `Inter`, `Instrument Serif`, `Geist`, and ALL `monospace` (`ui-monospace`, `Consolas`, `Courier New`, `monospace`).
  Explicit reset required: `button, input, select, textarea, code, kbd, samp, pre, dialog, svg text { font-family: inherit; }`. Use `font-variant-numeric: tabular-nums;` on proportional sans-serif timers and counters.
- **Weights:** Strictly `400` and `700` ONLY (never `300`, `500`, `600`, `800`).
- **Font Sizes (Max 4 Distinct Computed Values System-Wide):**
  - `--text-sm: 0.875rem` (`line-height: 1.5`) - Contextual `aria-describedby` microtext, metadata, version/protocol tags.
  - `--text-base: 1rem` (`line-height: 1.6`) - Body prose, learner essay editor/viewer, form inputs (`>= 1rem` prevents iOS auto-zoom), buttons, table cells.
  - `--text-lg: 1.25rem` (`line-height: 1.4`) - Section headings, criterion titles, modal `<dialog>` headings.
  - `--text-xl: 2rem` (`line-height: 1.25`) - Page title and task-level band estimate readout.
  - **OS Text Scale Rule (`modern-web-guidance`):** Include `<meta name="text-scale" content="scale" />` in `<head>` and **NEVER** set `font-size` on `html` or `:root`. Map `h1..h6`, `small`, `code`, `pre`, `button`, `input`, `select`, `textarea` explicitly to the 4 token sizes so browser UA defaults (`0.83em`, `1.17em`, `1.5em`, `13.33px`) never leak a 5th computed `fontSize`.
- **Geometry, Borders, Motion & Copy Bans:**
  - `border-radius: 0` everywhere (zero pill badges or rounded chips).
  - Zero `<hr>` elements and zero single-edge divider borders (`border-bottom`/`border-top` list separators). Separate sections with whitespace (`margin-block`, `padding`, `gap`); reserve full 4-sided `1px`/`2px solid` borders strictly for interactive controls, `<dialog>`, and structured tables/callouts where needed.
  - Zero animations or transitions globally: `*, *::before, *::after { transition-property: none !important; transition-duration: 0s !important; animation-name: none !important; animation-duration: 0s !important; scroll-behavior: auto !important; }`.
  - Zero em-dashes (`\u2014`) in any authored UI copy, labels, microtext, or synthetic prompts (never strip or mutate `\u2014` inside a learner's own submitted text).
  - Color is never the sole indicator: pair error/status/highlight states with explicit text prefixes, weight `700`, or `text-decoration: underline`.

---

## 4. Mandatory `modern-web-guidance` & Accessibility Checklist for `@builder`

1. **Contextual Microtext (`aria-describedby`):** Every interactive control or control group (`<fieldset>`) MUST render concise, plain-language helper text directly underneath (`0.875rem`) linked via `aria-describedby` (e.g., under Submit Writing: *"Bài viết này không dùng phút Azure Speech." / "This writing submission uses zero Azure Speech minutes."*; under Report Feedback: *"Phản hồi của bạn không tự thay đổi kết quả." / "Your report does not automatically change the score."*).
2. **Forms & Validation (`forms.md`, `accessible-error-announcement.md`):**
   - Visible `<label for>` stacked above `<input>`, `<textarea>`, `<select>`; radio groups (`2-5` choices such as Mode or Task) inside `<fieldset><legend>`.
   - Initialize `aria-invalid="false"`, validate on `blur` and `submit` (never yell on every keystroke; clear errors on `input`), check `!event.nativeEvent.isComposing` before handling `Enter` shortcuts, link error element ID into `aria-describedby` only while invalid, move focus to the first invalid control on failed submit, and announce dynamic errors/statuses via a single polite `aria-live="polite"` region.
   - Minimum `48px` (`3rem`) tap target height on interactive controls.
3. **Dialogs (`dialog.md`):**
   - Native `<dialog aria-labelledby="...">` opened via `ref.current.showModal()`.
   - Do **NOT** add `role="dialog"` or `aria-modal="true"`.
   - Apply `dialog:modal { overscroll-behavior: contain; }` and `dialog::backdrop { overflow: hidden; overscroll-behavior: contain; background: transparent; }`; scope open display rules to `dialog[open]`; reset `dialog.returnValue = ''` on close.
4. **Unicode Evidence Highlight (`highlight-text-ranges.md` + `sw-api-v1`):**
   - Slice strictly by Unicode code points (`const cps = Array.from(rawAnswer); cps.slice(start, end).join('')`), preserving astral emojis, Vietnamese NFD/NFC combining marks, and `\r\n` CRLF without `.normalize()`.
   - Verify `start >= 0 && end <= cps.length && start < end && slice === evidence.quote`. Only when verified, render React text nodes wrapping the matched slice in `<mark>`; otherwise do NOT highlight any text and display a clear evidence-mismatch notice.
5. **Speaking Recording (`media-capture` state lock + F2):**
   - Request microphone only on explicit user click; guard recorder state (`idle | starting | recording | stopping`); stop all `MediaStreamTrack`s on stop/unmount/navigation; show numeric timer + static state text; never infer `P` (Pronunciation) or fake overall Speaking score from text transcripts when audio/Azure capability is unavailable.
6. **Live vs Dev-Fixture Adapter Boundary:**
   - Default production build calls live `NEXT_PUBLIC_API_BASE_URL` (same-origin proxy or configured origin) and renders honest `unavailable` UI when backend is unreachable. Dev/E2E fixture adapter activates ONLY when `NEXT_PUBLIC_API_MODE=fixture` is explicitly set for `fixture_e2e` / local dev, and NEVER acts as a silent fallback when live API requests fail.
