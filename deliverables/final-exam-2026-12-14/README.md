# Final exam progress · 14 December 2026

This folder collects the current project and examination materials from the Codex workspace.

## Project

The repository contains the application source, its seven-sprint implementation, verification notes, and the latest assistant and timetable-planning work. This branch tracks the current feature work. The public Render URL is https://timetable-app-oa6b.onrender.com/.

## Examination materials

- Final project documentation.pdf is the authoritative Project_final.pdf supplied by the project owner. It replaces the earlier assembled report.
- Documentation update.docx and .pdf contain the deployment, architecture and verification update.
- Commission usability tasks.docx and .pdf contain independent scenarios for the examination commission.
- Submission comments.txt contains separated draft comments for the course submission. It deliberately contains no login passwords.
- Feature demonstration.mp4 is a silent 4:42 overview assembled from 35 user-story clips.
- Presentation review draft (not approved).pptx and .pdf preserve the current presentation draft for review. The team has not approved this design.
- Presentation overview.png previews the ten-slide draft.
- Slide 04 preview.png is the separately reviewed Building a Timetable slide.
- Four HTML files at the repository root preserve the generator and student-group design prototypes.
- tools/build_second_video.ps1 is the video assembly helper.

## Verification and remaining steps

On 14 December 2026, Render sign-in returned HTTP 200 for the available administrator, instructor and student demonstration accounts. Their published timetable endpoint returned 18 entries. PDF and XLSX exports returned HTTP 200. The admin workload and course data endpoints returned 200. The read-only solver preflight and a Gemini assistant question returned 200, and the Gemini answer was nonempty. Room availability was rechecked with the required status filter and returned 200.

Generation, publication, restoration and request decisions write data. The generated videos and the usability scenarios requiring new placements are for a disposable/resettable test database. Before the commission runs those scenarios, provide a dedicated resettable examination environment and distribute credentials privately. No credentials or secrets are included here.

The presentation is explicitly marked as a review draft because the team rejected its visual design. Replace it with a version approved by the team before presenting it as final.
