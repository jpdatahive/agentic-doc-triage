# Repository Rules

## Commit Recommendations

After completing any significant change to the codebase (e.g., new features, bug fixes, refactors, dependency or config updates, tests, or meaningful documentation updates), end your final response with recommended commit(s) for the user to apply:

- **Format:** Follow Conventional Commits (`<type>(<scope>): <summary>` or `<type>: <summary>`) in English, lowercase, imperative mood, matching this repository's history (`feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `ci`, `build`, `perf`).
- **Grouping:** Recommend a single commit for cohesive changes, or split into multiple atomic commits when the work spans distinct concerns (indicating which files belong to each).
- **Rationale:** Include a brief, concise explanation of *why* each commit is structured and scoped that way (in the user's conversation language).
- **Action:** Only recommend the commit(s); wait for the user to run or explicitly request `git commit`.

## SVG Diagrams of the Tool's Flow

When requested (or when a change modifies the tool's main flow), create or update an SVG diagram that visually explains how the tool works from start to finish.

### 1. Before Drawing: Understand the Actual Flow
- Read the entry point (CLI, `main`, routes, handlers) and the core modules. Do not invent steps: every node in the diagram must correspond to something that exists in the code.
- Write first, in 1 to 3 lines, the **question the diagram answers** (e.g., "What happens from the command to the final output?").
- List the steps, inputs/outputs, and decision points. Group internal details into a single node; show only what helps understand the whole picture.

### 2. Repository Visual Identity
The official source of visual identity is in `docs/style-references/`. **Read this directory before drawing any diagram** and treat its contents as the single source of truth for colors, typography, and style.

- List all files in the directory and read each one (brand guides, tokens, reference images, logos, examples). If there are reference images, observe the overall style: shapes, line weights, corners, density, and use of whitespace.
- Extract and note, before writing the SVG: primary color, accent color, background color, text color, status colors (success, warning, error), font (with fallback), border radius, and line/icon style.
- Use only colors and fonts found in `docs/style-references/`. Values must be copied verbatim (hex codes, font names), never approximated from memory.
- If the reference includes both light and dark versions, generate the diagram in both themes.
- If something required is missing (for example, an "error" color), derive it coherently from the existing palette and note that in your final response.
- If the directory is empty or inaccessible, stop and notify the user instead of inventing an identity. Only use a neutral, sober palette (2 to 3 colors + grays) if the user explicitly authorizes it.
- When finished, report which files from `docs/style-references/` were used and which values were extracted from each.

### 3. Clarity Principles (Understandable in ~10 Seconds)
- **One main flow**, in a single direction: left → right (preferred) or top → bottom. Avoid crossing arrows.
- **Between 5 and 9 nodes** on the main path. If it exceeds that, split into an overview diagram plus detail diagrams.
- **Short labels**, starting with a clear verb or noun ("Validate input", "Generate report"). Maximum ~4 words per node; extra details go in a smaller secondary line.
- **Number the steps** (1, 2, 3...) to indicate reading order.
- **Meaningful color**, always explained in a legend: e.g., input/output, processing, decision, error/exception. Never rely on color alone to convey information (combine with shape or icon).
- Decisions in diamond shapes with labeled branches ("yes"/"no"). Error paths in dashed style and distinct color.
- Use groupings (rectangles with a soft background and title) for layers or modules, such as "CLI", "Core", "Integrations".
- Align to a grid with uniform spacing and clear visual hierarchy: title > steps > details.
- Include a **title** and, when needed, a short **legend**. No decorative text.

### 4. Technical SVG Rules
- Single, self-contained file: no external images, no scripts, no remote fonts. Use `font-family` with fallbacks (e.g., `Inter, system-ui, sans-serif`).
- Define `viewBox` (no fixed `width`/`height` in px that break responsiveness) and an aspect ratio suitable for the README (~16:9 or wider).
- Text always as `<text>` (never converted to paths/curves). Minimum equivalent size of 12px.
- Arrows via `<marker>` inside `<defs>`; reuse styles with classes in `<style>` or `<defs>`.
- Accessibility: `role="img"`, `<title>`, and `<desc>` describing the flow in text; minimum WCAG AA contrast (4.5:1 for text).
- Support light/dark themes when the repository identity includes both: use `@media (prefers-color-scheme: dark)` inside `<style>` or generate two versions (`-light.svg` and `-dark.svg`).
- Keep the SVG readable and version-control friendly: indented, with `<g id="...">` groups named per step, without editor metadata.
- Target file size: under 50 KB.

### 5. Where to Save and How to Reference
- Save in `docs/diagrams/<flow-name>.svg` (e.g., `docs/diagrams/main-flow.svg`).
- Reference in `README.md` with alt text: `![Main tool flow](docs/diagrams/main-flow.svg)`.
- When changing the flow in code, update the diagram in the same PR.

### 6. Validation (Mandatory Before Finishing)
- Verify the XML is valid (`xmllint --noout file.svg` or equivalent).
- Render the SVG (browser, `rsvg-convert`, `inkscape`, or similar) and check: no clipped text, no overlapping elements, properly connected arrows, legible legend, colors faithful to the repository identity.
- Run the new-reader test: can someone who has never seen the project describe the flow just by looking at the diagram?
- At the end, report: what the diagram shows, which repository colors/fonts were used and where they came from, and the file path.

### Avoid
- Steps that do not exist in the code, or "idealized" flows.
- Excessive technical details (function or class names) in the overview diagram.
- Multiple reading directions, crossing arrows, meaningless icons, gradients, and heavy shadows.
- Colors outside the visual identity without justification.
