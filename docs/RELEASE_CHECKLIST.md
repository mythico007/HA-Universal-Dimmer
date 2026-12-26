# HACS and release checklist

This checklist describes required publication gates; completing local
preparation does not mean that HACS or Hassfest has accepted the repository.
The current manifest version is not automatically authorization for the next
release.

## Before a release

- [ ] Confirm the intended release version and tag naming with the maintainer.
- [ ] Update `custom_components/universal_smart_dimmer/manifest.json` to that
  version. Keep the HACS minimum Home Assistant version in `hacs.json`
  consistent with the minimum version stated in the README and verified
  runtime API requirements.
- [ ] Replace or supplement the `Unreleased` section in `CHANGELOG.md` with
  accurate notes for the selected release. Keep limitations and live evidence
  clearly distinguished from automated test results.
- [ ] Confirm both Apache-2.0 license copies are identical and retain the
  copyright notice `Copyright 2026 mythico007`. Review applicable
  third-party notices before distribution. Confirm GitHub recognizes the
  license on the default branch; the HACS check uses GitHub's detected license.
  The manifest declares no third-party `requirements`; Home Assistant and
  `voluptuous` are imported from the runtime. No vendored library or separate
  third-party notice was identified in the tracked file inventory. This does
  not establish the provenance or license obligations of every code fragment.
- [ ] Confirm the logo's usage rights and any required notices. The original
  generated image's embedded C2PA manifest identifies GitHub Copilot as its
  claim generator and marks its creation as algorithmic media; offline
  verification did not establish trust in the signing credential. The resized
  repository icon contains no C2PA manifest. These observations do not
  establish ownership or licensing.
- [ ] Confirm that `custom_components/universal_smart_dimmer/brand/icon.png`
  is a 256x256 PNG and that the public repository has relevant topics and a
  description. A default-catalog brand listing is a separate external step.
- [ ] Run the local test suite with `python -m pytest -q`. Parse
  `hacs.json`, the integration manifest, translation JSON files and
  `strings.json`; parse the GitHub Actions workflow as YAML; run
  `git diff --check`.
- [ ] Verify supported Home Assistant versions using the real frontend,
  including install/setup, options editing, matrix interactions, activation,
  upgrade/migration, unload and restart. Validate representative physical
  devices before making compatibility claims. Source inspection found selected
  APIs used by the integration in Home Assistant 2025.8.0, but did not test
  runtime behavior or establish minimum-version compatibility.
- [ ] Review the final changes, release notes, integration version, HACS
  metadata, license notices and known limitations. Confirm that the repository
  is public and that GitHub Actions is enabled and allowed to run the
  validation workflow.
- [ ] On the exact candidate revision, inspect the GitHub Actions run and
  confirm both HACS and Hassfest jobs succeed. Local checks do not substitute
  for these remote validators.

## Publishing

- [ ] Choose the release tag only after the release version is approved; make
  it match the version recorded in the integration manifest.
- [ ] Create and publish the GitHub release with the reviewed changelog notes.
  Do not publish a tag or release until the maintainer explicitly authorizes it.
- [ ] For a HACS default-catalog listing, follow the current HACS submission
  requirements and complete any external review. Otherwise, provide the
  repository URL and the HACS custom-repository installation instructions.
- [ ] If an external submission or workflow requires a GitHub token, configure
  it only in the repository or organization Actions secrets with the minimum
  required permissions. The current validation workflow does not define a
  personal-token secret; never put a token in repository files.
