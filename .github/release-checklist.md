# Release checklist

## Before merging to main

- [ ] Compare the candidate with the last stable tag. Check the version in `elastic_fit/_meta.py`, the Blender add-on listing, README and patch notes. Use a higher version for a new release.
- [ ] Run the [offline checks](../README.md#run-offline-verification). Review failures, missing results and skips. Keep the report and the exact ZIP tested. Never use a host-only build for distribution.
- [ ] Check the Windows x64 and Linux x64 libraries, license notices and fallback. Require both Blender 5.2.5 jobs in the [build matrix](workflows/build.yml). Match each installed suite receipt to the archive SHA-256, Blender version and suite fingerprint. Review every skip reason.
- [ ] Confirm that stable and nightly notes contain `BLENDER_MIN=5.2.0` and link to [v1.0.6 for Blender 3.2 through 5.1](https://github.com/VRC-Staples/Elastic-Clothing-Fit/releases/tag/v1.0.6). A legacy Blender installation must not offer the new ZIP for download.
- [ ] In disposable profiles, try a clean install and an upgrade from the last stable release. Check a real garment, detail groups, Apply, Cancel, reopening, Remove Fit, a corrective copy and FBX round-trip. Check Undo and Redo. Inspect the result in motion.
- [ ] Drag Distance from Body rapidly. Compare Apply with a fresh Preview at the final value. Cancel during a pending update and check that the garment stays restored. Rename the original mesh and reopen the file. Remove Fit must recognize the original, not a replacement with the old name.
- [ ] Compare the installed ZIP with the previous build on reserved garments and bodies. Inspect silhouettes, visible clipping, layer order and attachment points. Record safe refusals separately from applied fits. Keep private scenes and measurements out of CI.
- [ ] Review the [two-input fitting workflow](../ROADMAP.md) with an artist. Start with only the prefitted outfit and target body. Record placement help, retries and cleanup time. Inspect the openings on the visible body before accepting a lower clipping count.
- [ ] Check offline behavior, cancelled saves, download verification and restart on a test machine. Do not test updates on a working project.
- [ ] Review the tutorial and promo at normal speed, including the audio and credits. Confirm distribution rights before posting either file.

## Publication

- [ ] Obtain release approval **before merging**. A successful push CI run on `main` can trigger [stable publication](workflows/release.yml) automatically. Do not tag `dev` or create a competing release. A nightly is a prerelease from `dev`, not a stable candidate approval.
- [ ] Match the published tag to the approved commit. Compare the downloaded archive against `SHA256:` and `BLENDER_MIN=` in the release notes. Check Install from Disk, the legacy download and the patch notes link.
- [ ] For a manual hotfix, use the stable workflow on `main` only with explicit approval. The existing tag stays put. Retain the previous asset and notes, check the replacement digest, and document the exact repair commit. Prefer a new patch version when source changes.
- [ ] If a rolling nightly update stops partway, compare the tag, source commit, notes and asset digests before retrying. Keep the last verified download until a replacement is available.
