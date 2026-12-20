[中文](README.md) · English

# 🏗️ Kangmaojian Skills

#### Agent Skills repeatedly used in architectural construction-drawing review and verified with anonymous regressions

Three skills cover drawing lookup, architectural review and faithful delivery of existing review notes. The Windows reader includes our compiled helpers and source. No customer drawings, private indexes, standards, fonts or commercial CAD software are included.

## 📋 Contents

| Skill | In one sentence | Links |
|---|---|---|
| 🏢 [building-review](#-building-review) | Review architectural drawings sheet by sheet and form new, evidence-linked architectural opinions | [SKILL.md](building-review/SKILL.md) · [Workflow](media/building-review-workflow.svg) |
| 📝 [review-opinion-delivery](#-review-opinion-delivery) | Package reviewer-authored opinions and evidence into a verified Word deliverable without changing technical conclusions | [SKILL.md](review-opinion-delivery/SKILL.md) · [Workflow](media/review-opinion-delivery-workflow.svg) |
| 📐 building-drawing-reader V1.4 | Locate text, doors, windows and original views in DWG and PDF files | [SKILL.md](building-drawing-reader/SKILL.md) |

## 📦 Installation

In Codex, Claude Code, or another Agent Skills-compatible tool, say:

```text
Install this skill: https://github.com/jack20040828/kangmaojian-skills/tree/main/building-review
```

or:

```text
Install this skill: https://github.com/jack20040828/kangmaojian-skills/tree/main/review-opinion-delivery
```

With the official Codex installer, select the first-level skill directory:

```powershell
python install-skill-from-github.py --repo jack20040828/kangmaojian-skills --path building-review
python install-skill-from-github.py --repo jack20040828/kangmaojian-skills --path review-opinion-delivery
python install-skill-from-github.py --repo jack20040828/kangmaojian-skills --path building-drawing-reader
```

Start a new agent session after installation so the skills are rediscovered.

## ✨ Skills

### 🏢 building-review

> State what each drawing actually shows before deciding whether it complies.

Use this independent Skill for architectural site-plan, single-building, and architecture-owned specialty review. New workspaces use schema v1.7, adding obligation-level numeric comparisons, room-to-window associations, counterevidence checks, and design-responsibility screening to the autonomous AI review. Only `ai_ready` findings enter the report. Existing workspaces remain readable and are not migrated in place; no human confirmation or adjudication gates are introduced.

Good for:

- Architectural site plans, single-building drawings, and architecture-owned fire-safety, accessibility, waterproofing, energy, and green-building topics.
- Internal technical review that needs per-sheet closure, source citations, and evidence screenshots.
- AI-initial architectural review reports in the formal delivery template, with page-by-page Word QA.

Not for:

- Packaging opinions that already exist; use `review-opinion-delivery`.
- Structural, plumbing, electrical, or HVAC technical review.
- Administrative submission, qualification, or seal review.
- Formal citations from model memory when no lawful, current source is available.

Example prompts:

```text
Use building-review to inspect this architectural single-building drawing set.
Run an evidence-driven architectural site-plan review.
Review these architectural drawings and produce AI-initial opinions with evidence.
```

[![Building review workflow](media/building-review-workflow.png)](media/building-review-workflow.svg)

The review suite runs the existing 68 anonymous regression scenarios, 6 CAD safety tests, rule-expansion and source-mapping checks, plus v1.7 judgment and end-to-end report tests. The runtime catalog contains 162 rules. Four local knowledge layers remain distinct: discovery, authoritative standards, interpretation, and cases. Deterministic validation does not prove visual interpretation. No standards, real projects, or private indexes are bundled. Reports retain the formal templates and the `【AI初审】` title marker.

→ [SKILL.md](building-review/SKILL.md) · [High-resolution workflow](media/building-review-workflow.svg) · [Runtime requirements](building-review/references/runtime-requirements.md)

### 📝 review-opinion-delivery

> The reviewer owns the technical conclusion; the Skill makes it faithful, traceable, and deliverable.

Use this Skill to turn existing reviewer notes, marked drawings, screenshots, and the latest approved Word file into a formal deliverable. It preserves the latest approved document as the content authority, logs deterministic corrections, verifies opinion types and evidence provenance, and completes content plus page-by-page visual QA.

Good for:

- Packaging existing notes, marked PDFs, and screenshots into Word.
- Updating the latest reviewer-approved Word with evidence and consistent formatting.
- Comparing drafts and final documents while requiring confirmed mappings for deletion, narrowing, and many-to-one consolidation.

Not for:

- Finding new technical issues in drawings.
- Adding standards, strengthening or weakening conclusions, or inferring responsibility.
- Silently choosing a plausible version when authoritative sources conflict.

Example prompts:

```text
Use review-opinion-delivery to package these construction-drawing review opinions.
Combine my reviewer notes, marked PDF, and latest approved Word into the final deliverable.
Verify and format this already-approved architectural internal-review report.
```

[![Opinion delivery workflow](media/review-opinion-delivery-workflow.png)](media/review-opinion-delivery-workflow.svg)

New delivery workspaces use schema v1.3 without automatically migrating older workspaces. Independent editorial gates protect withdrawn sources, compare approved fields exactly, verify claim/image objects, separate crop and mark geometry, synchronize stable-ID references, support explicitly authorized PDF page/title locators, and bind full-page QA to current document hashes. No technical-review matrix is imported. Tests include existing v1.1/v1.2 regressions and 17 paired v1.3 anonymous cases.

→ [SKILL.md](review-opinion-delivery/SKILL.md) · [High-resolution workflow](media/review-opinion-delivery-workflow.svg) · [Runtime requirements](review-opinion-delivery/references/runtime-requirements.md)

### 📐 building-drawing-reader · V1.4

Send this request to your local Codex or mainland China WorkBuddy client with download and local file permissions.

~~~text
Install this drawing reader Skill and check my local drawing environment.
https://github.com/jack20040828/kangmaojian-skills/tree/main/building-drawing-reader
~~~

Install only the named directory in the active user skills folder. Keep the compiled helpers and all subdirectories. Back up an existing version outside the skill folders first. Open a new task, check the loaded location and run `scripts/start.cmd`. Try “Find this door number in the plan and the schedule. Show both original views and list unknowns.” This produces drawing facts, without a compliance verdict. No review library or Word installation is required.

Use 64-bit Windows 10/11 and Python 3.12 with PyMuPDF and Pillow. DWG needs pywin32 and licensed full AutoCAD 2021–2024. Native Tianzheng objects require a matching T20 V10 profile. Tested locally with Windows 11 and AutoCAD 2023. 2021/22/24 use the 2021 API and version selection tests, pending physical checks. 2025+ is outside scope. Review any unsigned component prompts yourself. Never weaken security settings.

[Setup](building-drawing-reader/references/首次配置.md) · [Native source](building-drawing-reader/native) · [Windows build script](build-reader.py) · [AutoCAD compatibility](https://help.autodesk.com/view/OARX/2027/ENU/?guid=GUID-A6C680F2-DE2E-418A-A182-E4884073338A)

On Windows, run  `python -B build-reader.py` with .NET Framework 4.8. This downloads three pinned AutoCAD.NET 24.0.0 reference packages. Only our binaries ship. Local rebuilds can change file hashes. The standalone reader has its own allowlist outside the two-skill synchronizer.

## 🧰 Runtime

| Capability | Main requirements |
|---|---|
| Review and delivery | Python 3.11+, `python-docx`, and Microsoft Word or LibreOffice for DOCX rendering |
| building-review | `pypdf`; Windows plus AutoCAD/Core Console only when CAD automation is needed |
| review-opinion-delivery | `Pillow`, `pypdfium2`, `pypdf`; Word COM export is available on Windows |

See each skill's `runtime-requirements.md` for dependencies and environment variables. The scripts validate traceability, formatting, and consistency. They do not replace professional architectural judgment or statutory construction-drawing review.

## 🔒 Public-release boundary

- No standards, policies, training material, case screenshots, or private indexes.
- No real project names, drawings, client data, review reports, or evidence screenshots.
- The two Word templates have their author, last-modifier, custom properties, and revision-session identifiers removed.
- GitHub Actions reruns anonymous regressions and blocks machine-local paths, private indexes, and Word privacy metadata.

## 🔄 Maintainer sync

`sync-manifest.json` provides an exact per-file allowlist for synchronizing the two development-source Skills. Newly discovered source files are blocked until explicitly classified. Local knowledge indexes, project data, deliverables, caches, and unselected working assets are never copied to the public repository.

Run a read-only preflight first:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/sync-public-skills.ps1 -SourceRoot "<development root containing both Skill directories>" -Check
```

Apply a validated snapshot to the local public repository:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/sync-public-skills.ps1 -SourceRoot "<development root>" -Apply
```

Apply, commit, push, and wait for GitHub Actions in one command:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/sync-public-skills.ps1 -SourceRoot "<development root>" -Apply -Publish -Message "Sync public Skills"
```

The synchronizer first builds a privacy-safe snapshot in a temporary directory, then runs syntax checks, public-boundary validation, and the complete anonymous regression suites for both Skills. It writes only after every gate passes and finally verifies that the development-source tree hashes are unchanged. `-Publish` is restricted to `main` and refuses unrelated working-tree changes.

## 🌟 About

These Skills grew out of repeated use, reviewer correction, and delivery QA in real architectural drawing-review workflows. They make evidence chains, professional boundaries, reviewer authority, and page-by-page verification reusable.

Issues and improvement suggestions are welcome.

[MIT License](LICENSE) · Free to use, modify, and redistribute

Made by [@jack20040828](https://github.com/jack20040828)
