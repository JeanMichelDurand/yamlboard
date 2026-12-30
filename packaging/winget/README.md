# yamlboard on winget

`winget install JeanMichelDurand.yamlboard` installs the Windows executable of a GitHub release
(`yamlboard-windows-x86_64.exe`, built by `.github/workflows/release.yml`) as a portable package: winget copies the
file and puts `yamlboard` on PATH. No Python needed.

## The first version, by hand

winget-releaser (below) only updates a package that is already in
[microsoft/winget-pkgs](https://github.com/microsoft/winget-pkgs), so the first version goes in through a pull request.

1. Publish a release that has the executable (a tag whose tree holds `packaging/yamlboard.spec`).
2. Write its manifests, and the conda recipe with them: `python packaging/make_packages.py --version X.Y.Z`
   ([../README.md](../README.md)). They land in `packaging/out/winget/` (git-ignored), under the path they take in
   winget-pkgs. For a local build, `python packaging/winget/make_manifests.py --exe PATH`, in `packaging/winget/out/`.
3. Test them on Windows: `winget validate --manifest <folder>`, then `winget settings --enable LocalManifestFiles`
   and `winget install --manifest <folder>`. Check that `yamlboard --help` runs in a **new** terminal: the PATH alias
   of a bare portable `.exe` comes from `Commands`, which the schema does not document for that case.
4. Fork microsoft/winget-pkgs, copy the `manifests/` folder into the clone, open the pull request. The validation
   pipeline installs the file and scans it; a moderator merges it, usually within days.

A one-file PyInstaller executable is often flagged by antivirus heuristics, which fails the validation. Signing the
executable (e.g. the SignPath Foundation's free signing for open-source projects) is the fix if that happens.

## Every later version, from release.yml

Once the first version is merged, the `winget` job of `release.yml` opens the pull request for each new tag. To turn
it on, in this repository's settings:

- the secret `WINGET_TOKEN`: a **classic** personal access token with the `public_repo` scope (winget-releaser does
  not support fine-grained tokens), of the account that owns the winget-pkgs fork;
- the variable `WINGET_SUBMIT` = `true`. Without it the job is skipped, so a release never fails on winget.
