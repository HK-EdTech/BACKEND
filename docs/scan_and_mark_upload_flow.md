# Scan and Mark upload flow

This document describes the one-time homework upload implementation reviewed on
2026-11-17. Frontend paths are relative to `C:/dev/FRONTEND_MVP`; backend paths are
relative to this repository. The class upload variant is not fully implemented.

## Status-change rollout

The active homework status names are `draft` and `mark_ai`:

| Previous homework status | Replacement |
| --- | --- |
| `prepare_upload` | `draft` |
| `check_scan_result` | `mark_ai` |

The database status changes were applied and verified on 2026-11-16.
The upload service now creates homework with
`draft`. Three existing `prepare_upload` records were migrated to `draft`;
ten records with null status were left unchanged. The master table now contains
only `draft` and `mark_ai`.
The migration changes existing rows and allowed master values; it does not start
AI marking or introduce an automatic transition to `mark_ai`.

These are homework-level labels. They do not replace submission, marking scheme,
or question document upload statuses. The frontend group label `Draft` is a
presentation category, separate from an individual artifact's lifecycle status.

Artifact upload confirmation now uses `raw_homework_processing` instead of `ocr`.
The three artifact master tables and existing records were converted and
verified: five one-time submissions, three marking schemes, and one question
document changed status; no class submissions needed conversion. This rollout
does not change homework status or automatically start the processing graph.

## 1. Status references and master tables

Three active frontend upload state machines reach `raw_homework_processing`: student submissions,
marking schemes, and question documents. Homework has a database status but no
equivalent lifecycle field in the one-time criteria Redux slice.

The database master values below reflect the verified homework and artifact
status updates:

| Entity | Frontend lifecycle | Database table | Master table and values |
| --- | --- | --- | --- |
| Homework | No dedicated lifecycle | `homework` | `master_homework_status`: `draft`, `mark_ai` |
| Submission | `prepare_upload -> uploading -> raw_homework_processing` | `homework_submission_onetime` | `master_homework_submssion_status`: `uploading`, `raw_homework_processing` |
| Marking scheme | `prepare_upload -> uploading -> raw_homework_processing` | `marking_scheme` | `master_marking_scheme`: `uploading`, `raw_homework_processing` |
| Question document | `prepare_upload -> uploading -> raw_homework_processing` | `homework_question_document` | `master_homework_question_document`: `uploading`, `raw_homework_processing` |

`homework_submission_class` also uses the submission master table. The spelling
`submssion` above is the actual database name.

The following core frontend files define or use the artifact lifecycle:

- `src/store/slices/ScanAndMark_homeworksubmissions_slice.ts`
- `src/store/slices/homeworkCriteria_OnetimeUpload_slice.ts`
- `src/store/slices/scanAndMark_statusGroups_slice.ts`
- `src/lib/scanAndMarkHelpers.ts`
- `src/lib/api.ts`
- `src/components/Scan_and_mark/submissionList/submissionlist_component.tsx`
- `src/app/globals.css` (processing animation)

The backend uploading controller/service and infrastructure-test fixture also
use the new status. Actual OCR utilities and the separate `/ocr/test` endpoint
remain unchanged.

`raw_homework_processing` currently records successful upload confirmation. It
does not establish that a processing graph has started or finished. Upload confirmation leaves the homework
status unchanged. The formerly misleading frontend/backend comments have been
corrected.

## 2. Frontend files and component hierarchy

The TypeScript alias `@/` maps to `src/` in `tsconfig.json`.

```text
src/app/layout.tsx
  StoreProvider
    src/app/scan-and-mark/page.tsx
      ScanAndMark(HomeworkCriteria=HomeworkCriteria_OnetimeUpload)
        HomeworkTypeContext.Provider
          HomeworkCriteria_OnetimeUpload
            Title, level, subject
            Four extra-information text areas
            Question Images and Marking Scheme buttons
            ImageUploadDialog
              PDF mode
              Images mode: add, reorder, delete
          InitialUploadArea (no submissions)
          SubmissionListDisplay (submissions exist)
            TriageBar
              Group filters and counts
              ScanAllDraftsButton
              RetryAllFailedButton
            Submission cards
            Add-student tile (Draft filter selected)
          SubmissionControlPanel (selected submission)
            Add, reorder, delete sheets
```

| File under frontend `src/` | Responsibility and inputs |
| --- | --- |
| `app/scan-and-mark/page.tsx` | Opens the one-time screen with no existing homework ID. |
| `components/Scan_and_mark/ScanAndMark.tsx` | Receives a criteria component and optional homework ID; creates an ID for a new draft, selects submissions, and composes the screen. |
| `components/Scan_and_mark/HomeworkTypeContext.tsx` | Supplies `onetime` or `class` to nested components. |
| `components/Scan_and_mark/homeworkCriteria/HomeworkCriteria_OnetimeUpload.tsx` | Reads criteria from Redux; saves text fields and prepared question/marking PDFs. |
| `components/common/ImageUploadDialog.tsx` | Receives images, PDF, and callbacks; provides exclusive PDF/image input modes and ordered image editing. |
| `components/Scan_and_mark/submissionList/SubmissionList.tsx` | Reads submissions and active group, filters cards, and adds students. |
| `components/Scan_and_mark/submissionList/submissionlist_component.tsx` | Cards, status overlays, bulk upload, retry, and triage controls. |
| `components/Scan_and_mark/submissionList/submissionControlPanel/SubmissionControlPanel.tsx` | Edits sheets for the selected submission. |
| `store/StoreProvider.tsx`, `store/store.ts` | Register reducers and expose the store to React. |
| `lib/scanAndMarkHelpers.ts` | Converts state into metadata, coordinates storage uploads and confirmation, and handles retries. |
| `lib/api.ts` | Calls backend APIs and performs storage PUT requests. |
| `common/utility/handleUploadFiles.ts` | Validates submission images and creates thumbnails. |
| `common/utility/imagesToPdf.ts` | Converts an ordered image array into one PDF. |
| `common/utility/computeChecksum.ts` | Calculates file checksums. |

The class criteria component and slice exist separately. They do not yet form a
complete class upload workflow.

## 3. Redux state and transitions

```text
store
  ScanAndMark_homeworksubmissions
    submissionList[]
      submission_id, studentName, createdAt
      sheets[]: id, File, thumbnail
      converted_pdf: File and metadata
      status_frontend
      err
  Homeworkcriteria_onetimeUpload
    homework_id, homeworkTitle, selectedLevel, selectedOneTimeSubject
    extra_information: questions, marking_guidance, marking_answers, question_filter
    questionImages[]
    questionsPdf_and_metadata
      question_document_id, File, metadata, status_frontend, err
    markingSchemeImages[]
    markingSchemePdf_and_metadata
      marking_scheme_id, File, metadata, status_frontend, err
  scanAndMark_statusGroups
    groups
    activeGroup (null means show all)
```

| Artifact | Slice | Transition table | Dispatch action |
| --- | --- | --- | --- |
| Submission | `ScanAndMark_homeworksubmissions_slice.ts` | `FLOW_FRONTEND_STATUSES` | `transition({ submission_id, event })` |
| Marking scheme | `homeworkCriteria_OnetimeUpload_slice.ts` | `FLOW_MARKING_SCHEME_STATUSES` | `transitionMarkingScheme({ event })` |
| Question document | `homeworkCriteria_OnetimeUpload_slice.ts` | `FLOW_QUESTION_DOCUMENT_STATUSES` | `transitionQuestionDocument({ event })` |

```text
Component/helper dispatches an event
  -> reducer looks up current status + event
  -> transition-table patch updates Redux
  -> useSelector subscribers render the new state
```

Redux does not automatically synchronize with the database. Helpers explicitly
call the backend and dispatch transitions. Browser files live in memory; this
flow has no durable draft restoration on browser reload. File values have
explicit Redux serialization-check exclusions in `store.ts`.

IDs are generated when new artifacts are prepared. Retries reuse those IDs.
The frontend text field `extra_information.questions` maps to database
`homework.question_text`.

## 4. Backend files and API hierarchy

| Backend file | Responsibility |
| --- | --- |
| `src/main.py` | Imports and registers the Scan and Mark router. |
| `src/modules/scan_and_mark/pydantic_model/scan_and_mark_pydantic_model.py` | Validates metadata, IDs, and criteria. |
| `src/modules/scan_and_mark/scan_and_mark_uploading_controller.py` | Create, confirm, retry, and error routes; transaction coordination. |
| `src/modules/scan_and_mark/scan_and_mark_uploading_service.py` | Ownership, records, paths, signed URLs, storage checks, and status writes. |
| `src/database.py` | Shared Prisma client and database lifecycle. |
| `prisma/schema.prisma` | Database models and status master-table relationships. |
| `src/ocrs/models/GoogleCloudVisionAPI.py` | Used by the separate OCR test endpoint. |

```text
Frontend helper
  api.ts
    HTTP /scan-and-mark/...
      Router registered by src/main.py
        Controller
          Pydantic validation
          Uploading service
            Prisma -> database
            Supabase Storage API -> signed URL / object existence

Frontend api.ts
  PUT signed URL -> Supabase Storage (file bytes bypass FastAPI)
```

All routes below are relative to `/scan-and-mark`:

| Method and route | Input / purpose |
| --- | --- |
| `POST /create-database-record-and-get-signed-url` | Homework ID, criteria, and PDF metadata; creates records and returns signed URLs. |
| `POST /retry-ensure-records` | Retry metadata; ensures records exist and returns upload URLs. |
| `POST /retry-check-storage` | Homework and artifact IDs; reports stored objects or provides new upload URLs. |
| `PATCH /submissions/{id}/confirm` | Confirms a submission and writes `raw_homework_processing`. |
| `PATCH /marking-scheme/{id}/confirm` | Confirms a marking scheme and writes `raw_homework_processing`. |
| `PATCH /question-document/{id}/confirm` | Checks question PDF existence and writes `raw_homework_processing`. |
| `PATCH /submissions/{id}/err` | Sets backend submission error. |
| `PATCH /marking-scheme/{id}/err` | Sets backend marking-scheme error. |
| `PATCH /question-document/{id}/err` | Sets backend question-document error. |
| `POST /ocr/test` | Separate PDF download/OCR test; not automatically triggered by upload confirmation. |

Storage object paths come from `STORAGE_PATH_ONETIME`,
`STORAGE_PATH_MARKING_SCHEME`, and `STORAGE_PATH_QUESTION_DOCUMENT`. Question
documents also have a canonical fallback path. One PDF per artifact is uploaded;
individual source images are not separately saved by this flow.

## 5. Complete upload flow

This is application upload orchestration, not a LangGraph graph.

| Step | Main function | Input | Output |
| --- | --- | --- | --- |
| Prepare materials | Upload controls and criteria callbacks | Images or PDF | Local files and metadata in Redux. |
| Begin upload | `handleConfirmUpload()` | Current Redux state | Selects `prepare_upload` submissions; advances artifacts to `uploading`. |
| Convert submissions | `convertSubmissionsToPdfs()` | Ordered submission sheets | Saved PDF and checksum on each successful submission. |
| Prepare request | `data_preparation_for_submission_and_criteria_onetime()` | Current submissions and criteria | JSON metadata without file bytes. |
| Create records | `create_database_record_and_get_signed_url()` | Metadata request | Records plus signed upload URLs. |
| Upload files | `upload_submission_marking_scheme_and_question_image_to_signed_url()` | Local PDFs and URLs | Concurrent uploads for submissions, marking scheme, and question document. |
| Confirm uploads | Confirmation helpers in `scanAndMarkHelpers.ts` | Successful artifact IDs | Backend `raw_homework_processing`, then frontend `DONE` reaches the same status. |

`upload_submission_marking_scheme_and_question_image_to_signed_url()` includes
all three artifact types. It reads `question_document_upload` from the
response and uploads `questionsPdf_and_metadata.file`.

```text
Select files and enter criteria
  -> local Redux draft
  -> Scan all drafts -> confirm
  -> selected artifacts: uploading
  -> convert submission images to PDFs
  -> POST metadata
  -> database transaction
       optional marking scheme: uploading
       homework: draft
       submissions: uploading
       optional question document: uploading
  -> generate signed URLs after transaction
  -> concurrent PDF uploads
       submissions -> storage -> confirm -> raw_homework_processing
       marking PDF -> storage -> confirm -> raw_homework_processing
       question PDF -> storage -> confirm -> raw_homework_processing
```

Homework status remains at its creation value after artifact confirmation.
Record creation and storage upload are separate operations; the database
transaction cannot roll back a later storage request.

Question and marking images are converted into PDFs when their image lists
change, including reordering or deleting an image. Selecting a PDF stores it
directly. Both modes wait for bulk upload before transferring the PDF to storage.
Submission images are converted only when upload begins.

The confirmation helpers in `src/lib/scanAndMarkHelpers.ts` are:

- `set_frontend_and_backend_status_of_submission_to_raw_homework_processing()`:
  confirms only the submission, then dispatches its `DONE`.
- `set_frontend_and_backend_status_of_marking_scheme_to_raw_homework_processing()`:
  confirms the marking scheme, then dispatches its `DONE`.
- `set_frontend_and_backend_status_of_question_document_to_raw_homework_processing()`:
  confirms the question document, then dispatches its `DONE`.

Each calls its API method in `src/lib/api.ts`. Failure can occur during
conversion, record creation, storage upload, or confirmation; errors are not
restricted to the end of the flow.

## 6. UI behavior by state

Lifecycle, error, and display group are separate concepts:

```text
prepare_upload --DONE--> uploading --DONE--> raw_homework_processing
                            |
                            +-- FAIL_CONVERSION -> conversion_failure
                            +-- FAIL_CREATE -> create_database_record_and_get_signed_url_failure
                            +-- FAIL_UPLOAD -> upload_to_signed_url_failure
                            +-- CLEAR -> err = null
```

Failure events retain `status_frontend`; they set `err`. `DONE` cannot advance an
artifact while an error is present. Only submissions use `FAIL_CONVERSION` in
their upload lifecycle; optional-document conversion happens during preparation.

The Check scan group was removed. Current groups are:

| Display group | Lifecycle statuses |
| --- | --- |
| Draft | `prepare_upload`, `uploading` |
| Mark with AI | `raw_homework_processing` |
| Completed | None configured yet. |

These groups are derived from submission lifecycle status, independently of
homework's database status. A confirmed submission now appears under Mark with
AI. If the Draft filter is selected, the card leaves that filtered list;
selecting Mark with AI or All shows it. Existing filtering and counting
functions handle this without special-case logic.

| Submission state | UI behavior |
| --- | --- |
| `prepare_upload`, healthy | Draft chip, sheet previews, delete control, per-card Scan button. |
| `uploading`, healthy | Draft chip and uploading spinner. |
| `raw_homework_processing`, healthy | Mark with AI chip and a subtle processing pulse in the group's color. |
| Error present | Red failure chip/overlay and per-card Retry. |
| Group filter changed | Cards filter by `groupForStatus()`; counters derive from Redux. |

The per-card Scan button and `handleCardAction` were restored at the user's
request. The handler remains a TODO; bulk Scan all drafts performs the upload.

The processing overlay pulses between opacity 0.5 and 1 over a two-second cycle.
Reduced-motion preferences disable the animation. This replaces the old scanning
sweep; uploading and failure overlays are unchanged. Question and marking
documents share the lifecycle status but do not have submission-card animations.

Bulk upload is displayed under the Draft filter and disabled while an upload is
running, required title/level/subject is missing, or no submission remains in
`prepare_upload`. A local lock prevents duplicate concurrent starts.

Question and marking upload buttons show PDF filenames or image counts. That
indicates local selection, not proof of successful remote upload. They do not
currently expose dedicated lifecycle/error indicators. Their dialogs support
PDF or images, not both, and commit local changes without Save/Cancel buttons.

## 7. Retry behavior and deferred gaps

| Error | Retry behavior |
| --- | --- |
| Conversion failure | Clear error, regenerate PDF, ensure records, upload. |
| Record creation / signed URL failure | Clear error, ensure records, obtain URLs, upload. |
| Upload / confirmation failure | Check storage; confirm existing objects or upload missing objects. |

`handle_retry_upload()` in `scanAndMarkHelpers.ts` separates these stages. A
per-card retry targets only that submission. Bulk retry can include failed
marking/question documents, but its UI entry point is still driven by failed
student submissions.

The following remain deferred rather than fixed by this document:

1. Retry all failed is hidden when only a question document or marking scheme
   fails. Optional documents need an accessible retry entry point.
2. Stored-submission and marking-scheme reconfirmation errors can interrupt
   later retries; failure isolation is incomplete.
3. Only question confirmation checks object existence before advancing status.
4. Question confirmation clears backend `err`; submission and marking
   confirmation do not consistently clear it.
5. The submission control panel does not enforce lifecycle-based editing locks,
   despite the confirmation dialog saying sheets cannot be added afterward.
6. Upload completion does not automatically call `POST /raw-homework/process`.
7. No implemented processing step advances submissions beyond
   `raw_homework_processing`; the processing pulse can remain active without a
   running processing graph.

The raw homework API separately accepts a homework ID, loads owned database
context and document references, then invokes the configured homework marking
graph. Its processing subgraph remains a placeholder. Coordinator task statuses
(`queued`, `running`, `result_ready`, `completed`) are independent of these upload
statuses.

## Verification of the artifact status update

- All seven infrastructure tests passed with the new confirmed-upload fixture.
- Mocked confirmation checks verified all three database writes, document
  response statuses, and unchanged homework status.
- Database checks verified all three master tables contain `uploading` and
  `raw_homework_processing`, with no remaining artifact `ocr` records.
- Frontend checks exercised the actual Redux reducers and confirmation helpers
  with mocked APIs. All three artifacts advanced correctly; submission counts
  moved from Draft to Mark with AI.
- Submission-card TSX syntax and CSS parsing passed; processing pulse and
  reduced-motion rules were verified. Visual browser review was not performed.
