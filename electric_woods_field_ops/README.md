# Electric Woods Field Operations

Open the authenticated **Field Operations dashboard** at `/desk/ew-field-dashboard`. On this machine the isolated pilot is at <http://127.0.0.1:8096/desk/ew-field-dashboard>. Use the isolated site's Administrator account or an assigned field account. Its local Administrator password is in the protected `dev/.env` beside this README.

## Walk through a site

1. Start a site visit. Give it a job code or recognizable title. A preliminary visit can have a Lead or Customer and acquire its ERPNext Project later. Enter shared protection, scope, decisions and notes once on the visit. Use the visit's Desk attachment control for private drawings and other project documents.
2. Choose **Add room**, name the room, select an active template and save. A second bathroom gets its own checklist. Use **Add related checklist** on a saved room to attach a separate inspection or construction template under the same room ID. The visit lists every checklist. **Project walkthroughs** on the dashboard opens all checklists linked through visits to a Project.
3. Expand a section, tap answers and use **Save** before leaving. An empty selection stays unanswered. The progress count includes visible questions. Add any number of measurements with a feature, dimension, unit and source. Examples include wall A, an opening and a shower curb. Enter a decimal, a fraction such as `4 9/16`, or a compound imperial reading such as `5' 3 1/2"`. Choose inches or feet for the compound form. For a measurement question, select it in the reading's **Related question** field.
4. **Photographs and documents** is at the bottom. Add a caption, choose whether to print the image, then use the camera or select a file. Save the checklist. Selected JPEG, PNG and WebP files render in the PDF. Other local document types appear in the manifest. Keep marked-up images and sketches with the relevant room.
5. Record unknowns, verification owners and exclusions. **Requires Follow-up** identifies an incomplete checklist that needs attention. The dashboard lists explicit outstanding notes, unknown answers and answered unresolved-item prompts. **Completed** locks the checklist. A manager can mark it **Reviewed**. **Revise checklist** starts an editable successor with the same room ID, readings, answers and photo references.
6. From the visit choose **Save package revision**. Draft packages may contain incomplete rooms. A manager can save a **Reviewed** package once current checklists are completed or reviewed. **Ready for Estimating** requires a reviewed revision matching the current visit. Outstanding decisions remain visible. A future estimate still requires separate human approval.
7. Open a saved revision for the complete PDF, a room PDF, JSON or an answers-only CSV. Re-downloading a revision reuses its ID. A later revision leaves earlier snapshots and their stored PDFs intact.

## Manage templates and access

**EW Field Worker** can create visits, capture checklists and save draft packages. **EW Field Manager** additionally manages templates and reviews/releases packages. These are shared internal field-team roles. Assign them only to people authorized to see the field team's records. Existing ERPNext roles govern access to linked ERP records. No user receives a new role during installation.

On **EW Checklist Template**, select Scope capture, Construction and QC, or Project management. Add rows for questions, group them by section name, choose a capture category and enter choices on separate lines. Each question has a stable ID. Conditional questions refer to the ID of an earlier choice and one of its options. Use the native row controls to insert, remove and reorder questions. **Organize sections** renames, removes or moves whole sections. Save the draft before activating. Archive an obsolete version or use **Create revised draft** to retain its question IDs and edit a successor. Each started checklist captures its own question definitions.

The install seeds five scope and sixteen construction/QC starter templates as drafts. The isolated site also has site-specific working drafts and separately titled fictional pilot copies for hands-on testing. The external template input can be loaded on an authorized site using `bench --site SITE execute electric_woods_field_ops.setup.import_drafts --args '["/protected/path/templates.json"]'`. Existing titles are skipped. Keep the source input and backups outside version control. Each entry has a title, purpose and a questions array matching EW Question.

## Export contract

Authenticated read endpoint

```text
GET /api/method/electric_woods_field_ops.packages.export_package?name=PACKAGE_ID&format=json
```

Formats are `json`, `pdf` and `csv`. Supply `checklist=CHECKLIST_ID` to restrict the export to a particular checklist in that revision. To discover packages use Frappe's authenticated `GET /api/resource/EW%20Visit%20Package` with standard filters on `visit` and `stage`. Use an account with the required read permissions. Internal exports contain ERP IDs, user references and potentially identifying notes and photographs. Review the material and its metadata before any external handoff.

JSON schema version 1.0 has an envelope with package ID, revision number, stage, issuance timestamp, author and revision notes. The `visit` object contains visit and ERP IDs, visit date, shared scope, unresolved items, notes, document references and the current checklist for each revision chain. Room entries include distinct room/checklist/template IDs, predecessor, status, timestamps, responsible user, outstanding items and five category arrays. Each question retains its wording, options, type, required flag, condition, visibility and saved answer. A hidden question may retain an earlier answer. Consumers must respect visibility. Empty/unanswered values must remain missing. Explicit No, Unknown and Not Applicable carry distinct meanings.

Measurement rows have a stable ID, optional question ID, feature, dimension, category, source, entered text, unit, numeric value and exact numerator/denominator in that unit. A photograph/document entry has its File ID, authenticated URL, SHA-256, optional question ID and caption, report selection and supported image type. Match the visit and room identifiers before using a measurement. Scope actions may be tagged on template questions. CSV provides one row per question with JSON-encoded answers. Use JSON to retrieve the complete measurement register and evidence metadata.

## Install, update and recover

The app uses Frappe and ERPNext 16.61.0, the existing MariaDB/Redis services, Python 3.14 and WeasyPrint supplied by this Frappe image. The AI Assistant is present in the integration environment. Application code uses Frappe's document, file, permission and Desk APIs. No external account, AI service or price database is required.

For the localhost development environment, run `electric_woods_field_ops/dev/site.sh` from the parent worktree. It uses a separate Compose project, volumes, generated local credentials and port 8096. The development Dockerfile builds from the existing pinned `desk-dictation-dev` image. Run the field tests in its dev directory:

```bash
docker compose exec -T backend bench --site frontend set-config allow_tests 1
docker compose exec -T backend bench --site frontend run-tests --app electric_woods_field_ops
```

Run existing-app regression suites on a **fresh synthetic site**. The existing suite leaves some fixtures behind on reused sites.

Operational installation requires owner approval and a maintenance window. Preserve the original image digest, app sources, site configuration including its encryption key, and deployment configuration. Take a full backup with `bench --site SITE backup --with-files --ignore-backup-conf --backup-path PRIVATE_DIR`. Verify the database gzip, both file archives and hashes. Copy them to protected backup storage. Restore to an isolated site with the same app versions before proceeding. Retain an independently protected off-machine copy under the site's backup policy.

For an approved rollout, package this directory as the separate bench app `electric_woods_field_ops` in every Frappe service image. Preserve all original installed apps and assets. Register the app with the bench, run `bench --site SITE install-app electric_woods_field_ops` during the approved window, clear cache, and restart the affected services. Load the authorized draft definitions, review role assignments with the owner, then verify login, Desk, private files, package export and the existing apps. For updates, back up again, deploy the tested image and run `bench --site SITE migrate`.

For recovery, first restore into an isolated target with independent volumes and no external integrations. Use the previous image and app set. Provide the original encryption key through the site's protected configuration, retaining the target database connection settings. Run `bench --site TARGET restore DATABASE.sql.gz --with-public-files PUBLIC.tar --with-private-files PRIVATE.tar` using that target's DBA credentials. Verify apps, data, private files and access before any approved cutover. Record writes made after the backup and reconcile them before switching. Uninstalling an app deletes its data and is unsuitable as a recovery procedure.

## Bathroom Walkthrough R03 on the pilot site

From a saved visit choose **Add room**, select **Bathroom Walkthrough R03**, enter the room name and save. Follow the numbered sections and enter readings at their questions. Each photo slot accepts a private image. The site-specific definition can be imported as a draft using the import procedure above and activated by a field manager.

## Field Operations photo markup

On a saved room, open **Mark up** on a photograph. Draw with **Pen**, or choose **Text**, type a label and tap the photo to place it. Choose a color for each mark. **Undo** removes the latest mark. Select **Use markup**, then save the room. The original photo stays available. Selected report photos show the marks in the PDF, and JSON includes the mark coordinates and colors.
