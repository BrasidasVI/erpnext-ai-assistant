# Field Operations development log

## Environment and isolation

Audited November 30, 2026. The operational Compose project serves the frontend site at 127.0.0.1:8080. Bench reported Frappe and ERPNext 16.61.0 and AI Assistant 0.0.1. The site database runs MariaDB 11.8.10. Redis cache/queue, scheduler, worker, websocket, nginx, backend and speech services were present. The site had 12 Custom Fields, 189 Property Setters and zero Workflows or custom-flagged DocTypes. The AI Assistant has its own standard DocTypes and Desk extensions. No EW-prefixed DocTypes, matching workspace or field roles were found. The operational checkout was already three commits ahead of its remote.

A full database, site-config, public-file and private-file backup was saved under the owner's protected local backup directory. Verified the gzip, tar listings and SHA-256 checksums after copying it out of the container. This is a same-host backup. Synthetic data was used for restoration rehearsals. No production dataset was copied into the development site.

Created the separate worktree on branch `codex/field-operations`, the independent `ew-field-dev` Compose project and private volumes on port 8096. Development services use the existing pinned image and install the new app alongside the unchanged applications. The production checkout, production services, roles and proxy configuration were left in place. Post-work checks confirmed the same operational customization counts, zero EW DocTypes, a successful ping and the live AI picker showing GPT-6.2-Sol with six effort choices.

## Source review and decisions

Read the relevant working documents in both supplied development folders, the separately supplied Project Manager Checklist and the approved Illustrated Document Style Standards v1.7. The full internal question import is kept outside Git. The exact light logo embedded in the approved style master supplies the internal report mark. The PDF uses Letter paper, binder margins, numbered rooms, dark type, ivory panels and fine gold rules.

| Source | Finding and implementation decision |
|---|---|
| Bathroom and Kitchen Tablet Scope Forms | Primary and original extracted text match after trimming outer whitespace. Six walkthrough stages per room cover doorway, access, removal/retention, services, finishes and handoff. The private import retains source question labels and guidance. Repeated readings, explicit units, provenance, extra scope prompts and bottom-of-form photo collection extend that draft. |
| Bathroom and Kitchen Estimating Scope Guides | The two folder copies also match in extracted text. The guides overlap the tablet forms but use bracketed writing prompts. Kept the tablet wording as the starting version. |
| Room by Room Estimating Capture | Folder copies match in text. One job cover, repeatable rooms, fixed wall labels, nonrectangular runs, openings, and separate remove/keep/install/verify records informed the visit/room model. The recommendation to capture on a fillable PDF conflicts with the current Frappe brief. PDF is an export here. |
| Mobile Field App Build Brief | Folder copies match in text. The document describes an ODK-first pilot and earlier future website ideas. The current request chooses Frappe. Used the fictional bathroom measurement and revision scenario as an acceptance case. Existing estimating and accounting systems remain independent. |
| Project Manager Checklist and Construction SOP Review | Separate six-phase project-management draft. The two SOP copies match in extracted text. Project-management checkpoints, evidence, N/A reasons and hold/release notes belong to the PM template. The isolated import includes checkpoint wording and stage-gate prompts. Staff record decisions manually. An entry in a checklist grants no authority to start work or make a payment. |
| Renovation Workflow from Inquiry to Warranty | Owner-review lifecycle document provides context for handoffs and responsibilities. It was not imported as another copy of the walkthrough checklist. |
| Document Style Standards | Used the approved internal-document treatment. The homeowner handover cover and proposal totals relate to other document types. |

The duplicate comparison covers document text. Artwork, comments and revision histories may differ. No source documents were edited, moved or deleted. No native bathroom Google Form appeared in Drive discovery or in the links of the tablet forms, scope guides or mobile brief. The supplied working documents establish the draft content. Exact Google Form branching, required flags and original answer options still need the form or an export.

## Implementation

| Files | Purpose |
|---|---|
| `pyproject.toml`, `dev/`, `hooks.py`, `modules.txt` | App packaging, pinned integration environment, isolated installation and Desk entry |
| `field_operations/doctype/` | Visit, template, question, checklist, measurement, evidence and immutable package records, form controllers and phone controls |
| `validation.py`, `revisions.py`, `files.py` | Type/visibility and completion checks, exact fractional measurements, stable room and measurement lineage, private attachment checks |
| `packages.py`, `report.py`, `public/` | Versioned snapshots, authenticated exports, stored consolidated PDF and approved report mark |
| `field_operations/page/`, `workspace/`, `sidebar/` under the module | Dashboard, project filter, quick actions and workspace navigation |
| `setup.py`, `tests/test_capture.py`, `README.md` | Draft seeding, protected source import, integration tests and operations/API guide |

Phone capture uses an authenticated Desk form with collapsible sections, native file upload and plain HTML controls. Template editing uses native editable child rows. A saved checklist snapshots its template. A saved package snapshots the current room revision chains, links and evidence hashes and stores the consolidated and individual room PDF bytes for newly issued revisions. Retained attachment references avoid copying image files when a room is revised.

## Tests performed

- Six Field Operations integration tests passed. They exercise role restrictions, required conditional questions, partial saves, invalid and fractional readings, revision and template locks, unchanged reviewed content at release, multi-room snapshots, distinct checklists sharing a room ID and the three export types.
- Chromium at 390 × 844 opened the actual dashboard and bathroom form, changed an answer, saved and reloaded it, found both private image previews, checked the page width and completed the checklist. A second browser run used the mobile dialogs to add and edit a fractional reading, select a local image, upload it privately, caption it and save. Authenticated HTTP checks independently verified the saved records. A hardware camera and real Android keyboard were not exercised.
- The HTTP pilot captured a 108 × 60 × 96 in bathroom, separate 32 × 60 in shower readings and a fractional opening. It preserved drain relocation and glass questions for verification. A later room revision changed the vanity from 60 to 48 in and retained the original room, measurement ID and photo references. The package included a second room. Repeated JSON downloads agreed.
- Guest and authenticated non-field accounts were denied the room record, package download and a known private photograph URL.
- Exported the full PDF, individual bathroom PDF, JSON and answer CSV. Rendered all pages of the final example PDFs for visual inspection. Selected images were synthetic placeholders. The review sample is revision 5.
- Restored a complete pre-install synthetic backup into an independent database and verified the original installed apps. Restored a post-install backup with files into another database. Revision 5 JSON, stored PDF bytes and both private image hashes matched the source site.
- Existing AI Assistant tests on clean sites gave 160/161 both before and after installing Field Operations. Both runs failed `test_unclear_edit_changes_nothing_until_answered` with two tasks where one was expected. A repeat on a used site also failed document search due to a prior test fixture. That second failure did not recur on a fresh site. Four runner tests and two desktop shortcut tests passed.
- Rebuilt and migrated the isolated app. An nginx restart after the backend restart corrected a stale upstream address in the isolated stack; the development boot script now restarts nginx and checks the HTTP endpoint.

## Outstanding acceptance and deployment

The bathroom source was subsequently resolved with R03. Walk through the real phone camera, keyboard and file picker. The pilot requires connectivity when saving. Capture roles currently share the field team's records. Review that access model before assigning operational users. No field-app runner account or external service is required. The production AI runner was checked in place and its Desk picker worked. A production restart, installation, migration, role assignment or network change requires a separate deployment approval. Backup, recovery and update commands are in README.md.

## Bathroom Walkthrough R03

Located the seven-page fillable PDF through the working-reference link in the renovation workflow. The isolated site now has an active R03 template. The private source bundle includes the PDF, conversion script and reimportable JSON. All 67 original fields retain their source identifiers and sequence across 14 sections. Four upload prompts implement the printed photo placeholders. The source's selection placeholder maps to unanswered. Its saved job-specific selections are excluded from defaults. Follow-ups remain visible as specified on the form.

A 390 × 844 browser check compared all choice lists and section headings, added and edited a linked fractional measurement, uploaded a linked private photograph, saved, reopened and completed an R03 walkthrough. An authenticated export check confirmed its recorded value, open decision, unanswered field and photo link in JSON, and successfully downloaded the PDF. Seven field-app integration tests passed. The pilot also has a separate blank practice walkthrough. Production installation and physical-device acceptance remain pending.

## Production rollout, November 30, 2026

After owner approval, the deployment image included Field Operations alongside the existing apps. The update used a verified local backup and retained the existing runner CLI version. The production site completed installation and migration. An authenticated phone-sized Chromium session opened the live dashboard and found Start site visit and Bathroom Walkthrough R03. The active template matched the protected source across all 71 prompts. Four site-specific working templates were imported as drafts. The practice visits stayed on the pilot site. The existing record counts tracked by the backup script matched after deployment. The AI picker reported online with ten models and six effort choices. Production access was verified with Administrator through the local origin. The external address required Cloudflare authentication. Physical phone camera capture and remote sign-in remain for hands-on testing.
