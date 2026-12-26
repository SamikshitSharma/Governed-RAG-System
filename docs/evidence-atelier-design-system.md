# The Evidence Atelier

**Governed RAG** · Knowledge with provenance.

The design system serves the local dissertation application, *A Governance-Aware Retrieval-Augmented Generation Framework for Secure and Trustworthy Enterprise Knowledge Management*.

## Graphical identity

The provenance mark combines two open containment brackets, three document lines and one evidence point. The masthead uses a compact version, the sign-in figure studies the same geometry, and the favicon pairs it with a paper background. In the assistant, bracketed numbers point to evidence explicitly named in the released answer. Connecting rules organize provenance and lifecycle data. All decision states carry text, with colour and icons as secondary cues.

## Type and font provenance

The official Google Fonts CSS API provided the unmodified Latin WOFF2 assets below. The checked-in font binaries are built into the local Next.js asset bundle and require no external browser requests. The application preloads the reading and interface fonts. The technical font loads when needed. The copy of each SIL Open Font License 1.1 notice is served from the application and included in the standalone and container packaging.

| Family | Range and role | Official WOFF2 | Redistribution notice |
|---|---|---|---|
| Source Serif 4 | Roman variable, requested 400–700 with optical sizing. Display, editorial headings and reading text. | [Google Fonts, v15](https://fonts.gstatic.com/s/sourceserif4/v15/vEFI2_tTDB4M7-auWDN0ahZJW1gb8tc.woff2) | [OFL Source Serif 4](../public/font-licenses/OFL-source-serif.txt) |
| IBM Plex Sans | Roman variable, requested 400–600. Navigation, controls and supporting copy. | [Google Fonts, v23](https://fonts.gstatic.com/s/ibmplexsans/v23/zYXzKVElMYYaJe8bpLHnCwDKr932-G7dytD-Dmu1syxeKYY.woff2) | [OFL IBM Plex Sans](../public/font-licenses/OFL-plex-sans.txt) |
| IBM Plex Mono | Roman 400. Identifiers, stages, dates and comparable measurements. | [Google Fonts, v23](https://fonts.gstatic.com/s/ibmplexmono/v23/-F63fjptAgt5VM-kVkqdyU8n1i8q1w.woff2) | [OFL IBM Plex Mono](../public/font-licenses/OFL-plex-mono.txt) |

Notices were retrieved at Google Fonts revision `659809eda7ec80537c26fcc286990c183a71dab0` and retain their original attribution. [Adobe Source Serif 4](https://github.com/adobe-fonts/source-serif) · [IBM Plex](https://github.com/IBM/plex) · [Google Fonts licence source](https://github.com/google/fonts/tree/659809eda7ec80537c26fcc286990c183a71dab0/ofl)

| File | SHA-256 |
|---|---|
| `source-serif.woff2` | `f2ea9c12d2fe9bd3a9589b02ad2c0909da88f30938c91adc838c4f4098f9f9e0` |
| `plex-sans.woff2` | `e2291e842cf5af167122a22881a740c7f2dda7716f1e8cd76680264f4a859470` |
| `plex-mono.woff2` | `7ced53420784c93cecccb7c27237594f0e41e5a7990581565f0aef8eda9e9d2f` |

Landing display is 48–96 px. Workspace headings are 32–48 px. Answer headings are 28–36 px, and the answer uses 18–19 px with 1.65 line height and a maximum measure of 65 characters. Interface text is 14–16 px, and annotations are approximately 12–13 px. Text outside the shipped Latin subsets uses system fallback.

## Tokens and composition

| Semantic token | Paper and Ink | Midnight and Porcelain |
|---|---|---|
| Background | `#F6F3EB` | `#151820` |
| Surface | `#FFFDF8` | `#1C2230` |
| Text | `#1A2130` | `#F1EEE6` |
| Secondary text | `#545D69` | `#B6BDC9` |
| Action and focus | `#2449B8` | `#A9BCFF` |
| Decorative rule | `#D5D4CE` | `#363D4D` |
| Input boundary | `#78818D` | `#8893A8` |
| Answer | `#17664E` | `#82D6B6` |
| Flag | `#8B5100` | `#F4C779` |
| Refuse | `#A12E36` | `#FFA8AA` |

Layout uses a 4, 8, 12, 16, 24, 32, 48, 64 and 96 px spacing scale and a 1,360 px maximum canvas. Structure comes from typographic contrast, lines and space. Small radii support actionable controls. Dialogs carry elevation. The masthead navigation collapses below 881 px, and the archive changes from aligned rows to stacked entries at 650 px and below.

- **Sign-in.** Editorial headline and provenance figure sit alongside visibly accessible token authentication. Smaller viewports put the form immediately after the introduction.
- **Knowledge Assistant.** A composer and authenticated context precede a ruled reading layout. Evidence is displayed in the margin on desktop and follows the answer at narrow widths. On ANSWER, only explicit `[Document n]` references with authorized terminal metadata become controls. Unmatched references are plain text. Selecting a reference moves focus to its note, and closing the note returns focus to the inline reference. The production citation endpoint verifies authorization and version before returning text.
- **Governance Inspector.** Numbered stages share a connecting rule. Authorized users can expand actual reported stage details and available timings. All roles see the terminal decision and their permitted trace information.
- **Knowledge Base.** Inventory uses a single responsive list. Detail and history surfaces sit near the search and classification controls. Native dialogs retain version preconditions and focus restoration.
- **Research Laboratory.** A publication-style contents list leads to digest-verified observational sections. Each integration unit stands for one recorded case, with exact denominators in text. Expanded benchmark figures and frozen exploratory metrics remain distinct.
- **Audit and system.** Ruled chronological rows keep actors and operations scannable, with technical metadata in Mono. System configuration, active storage and actual query execution remain distinguishable.

## Interaction and motion

Hover and press feedback use 120 ms. Selection and evidence highlighting use 180 ms. The release rule, navigation and document appearance use up to 220 ms. Evidence expands within its note with a 250 ms positional transition. Motions are small, resolve without delaying release text, and are disabled when reduced motion is requested. Theme selection preserves the authenticated application state. Mobile navigation supports Escape with focus return. Existing session, submission and catalog protections remain authoritative.

## Local use

Operation 09D reuses the pinned Windows environment and the accepted catalog. The build is isolated from the earlier Operation 09 bundle. Use the existing operator-managed local identity workflow if a token has expired.

```powershell
.\scripts\operation09.ps1 -Action BuildUi -Atelier
.\scripts\operation09.ps1 -Action ServeApi -Atelier
.\scripts\operation09.ps1 -Action ServeUi -Atelier
```

Run the last two commands in separate terminals and open [the local app](http://127.0.0.1:3010). The local API binds to port 8010 and starts with hosted approvals cleared.
