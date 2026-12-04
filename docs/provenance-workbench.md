# Governed RAG Provenance Workbench

The Provenance Workbench presents the question, current evidence path and release record as parts of one inquiry. The interface uses a three-bar mark and a geometric aperture on sign-in. The aperture depicts the passage from identity to evidence to release. It has no live instrumentation.

## Composition and interaction

- The desktop rail groups accessible destinations around the active corpus. The mobile Workspace menu presents the same role-filtered actions. Escape closes the menu and returns focus.
- The assistant keeps the composer and the evidence path adjacent on wide screens. Click or press Enter on a stage after a terminal response to open the inspector and focus the exact named stage. Current stage outcomes come from the API and appear only after the terminal response.
- Answer references open the matching authorized source and focus the opened note. Closing the note returns focus to the reference. Excerpts are still loaded from the authorized API only when open. Refusals and flags show their terminal reason without draft text.
- The archive has a searchable index, selected record and version display. At larger widths it keeps the index and selected record visible side by side. Catalog changes use the existing native dialogs, version preconditions and authenticated mutation endpoints.
- The research chart uses the same numerator and denominator as the historical pilot table. Choosing a measure changes the displayed comparisons. The feasibility snapshot, current development study and future adjudicated held-out work remain separate.

The shared workspace tokens are in app/workbench.css. Both themes use the self-hosted Plex Sans for navigation and controls, Source Serif for released prose, and Plex Mono for identifiers, provenance and timings. Semantic outcomes use text and icons as well as color. Motion respects the system reduced-motion preference. The design makes no external asset requests.

## Reproduce locally

Use the operational release Compose files and the verified synthetic state. On Windows, GOVERNED_RAG_UI_BUILD=engineering selects the independent .next-engineering build directory. The Demo fixture continues to use the separate read-only synthetic index. The browser smoke suite accepts a loopback origin and local token directory through the environment variables listed in tests/demo-browser.cjs. Keep screenshots and token files out of Git.

The frozen dissertation archive remains a distinct historical build. The new experience requires owner visual acceptance before main-branch integration or broader publication.
