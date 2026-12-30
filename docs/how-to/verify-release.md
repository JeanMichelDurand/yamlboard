---
title: "Verify a release"
description: "Check that a yamlboard wheel, executable or container image was built by the project's own release workflow, and read the list of components it contains (SBOM)."
---

# Verify a release

Check a file before you install it or copy it to an internal repository: that this project's release workflow built
it, and what is in it. This applies from yamlboard 1.11.

| What you install | Proof of its origin | List of components |
|---|---|---|
| Wheel, source archive | GitHub attestation, and PyPI's own | `yamlboard-X.Y.Z-wheel.cdx.json` (CycloneDX), for the wheel |
| Standalone executable | GitHub attestation | `<file name>.cdx.json` (CycloneDX) |
| Container image | GitHub attestation, by digest | SPDX, one per platform |

The lists are attached to the [GitHub release](https://github.com/JeanMichelDurand/yamlboard/releases). The wheel and the
source archive are built once: GitHub and PyPI have the same files.

## A file

With the [GitHub CLI](https://cli.github.com), signed in (`gh auth login`):

```bash
gh release download vX.Y.Z --repo JeanMichelDurand/yamlboard --pattern 'yamlboard-linux-x86_64*'
gh attestation verify yamlboard-linux-x86_64 --repo JeanMichelDurand/yamlboard \
  --signer-workflow JeanMichelDurand/yamlboard/.github/workflows/release.yml \
  --source-ref refs/tags/vX.Y.Z
```

The command fails, with an exit code other than 0, when the file was changed or comes from elsewhere. `--signer-workflow`
also refuses a file attested by another workflow of the repository, and `--source-ref` one built from another version
or branch. The same command checks a wheel downloaded from PyPI:

```bash
pip download yamlboard==X.Y.Z --no-deps
gh attestation verify yamlboard-X.Y.Z-py3-none-any.whl --repo JeanMichelDurand/yamlboard \
  --signer-workflow JeanMichelDurand/yamlboard/.github/workflows/release.yml \
  --source-ref refs/tags/vX.Y.Z
```

## PyPI's attestation

PyPI keeps its own proof of which repository published a file. To check it without a GitHub account:

```bash
pip install pypi-attestations
pypi-attestations verify pypi --repository https://github.com/JeanMichelDurand/yamlboard \
  pypi:yamlboard-X.Y.Z-py3-none-any.whl
```

`pip install` does not check attestations by itself.

## The container image

A tag can be moved to another image, a digest cannot. Read the digest, check it, and deploy that:

```bash
docker buildx imagetools inspect ghcr.io/jeanmicheldurand/yamlboard:X.Y.Z     # its "Digest: sha256:..." line
gh attestation verify oci://ghcr.io/jeanmicheldurand/yamlboard@sha256:... --repo JeanMichelDurand/yamlboard \
  --signer-workflow JeanMichelDurand/yamlboard/.github/workflows/release.yml \
  --source-ref refs/tags/vX.Y.Z
docker pull ghcr.io/jeanmicheldurand/yamlboard@sha256:...
```

## The list of components

CycloneDX and SPDX are the formats vulnerability scanners and inventory tools read: give them the file attached to the
release. An executable's list names the Python packages it was built from: it may hold a little less, and Python itself
is not in the list. From yamlboard 1.14, both CycloneDX lists also name the JavaScript that yamlboard carries, Vega and
Vega-Lite, which draw the charts of [HTML files](export.md#an-html-file); the image's SPDX list does not. A wheel does not contain its dependencies: `pip`
picks their versions when you install, so scan your own environment too.

## What this proves, and what it does not

- It proves which repository, workflow and commit a file was built from, and that it has not changed since.
- It does not prove that the code, or a dependency, has no flaw. Report one through
  [SECURITY.md](https://github.com/JeanMichelDurand/yamlboard/blob/main/SECURITY.md).
- It is not a Windows code signature: Windows can still warn about the executable.
