# Mimovira 0.1.0 Windows packaging

Check that .github/workflows/windows.yml and .github/workflows/package-windows.yml are present on the default branch. Select Actions > Build and test Windows packages > Run workflow on the default branch. A run builds unsigned x64 packages. Wait for both jobs to pass before using the Windows-x64 artifact. Extract that artifact once and attach its three files individually to a draft release. No step publishes a release.

The workflow checks a fresh build on a disposable Windows runner. Test both launch paths and live tracking on a physical PC before publishing. The checksums apply only to the files from the same run. The compiler, file timestamps and compression can change checksums across builds. Do not mix files from different runs.

For a local build, use Debian 13 with the packages listed in the workflow and run bash packaging/build.sh from a clean project checkout. The script stages its files in a temporary directory. The runtime and universal Python dependency are pinned by SHA-256. Keep private settings out of source control. This packaging configuration is specific to v0.1.0. Before tagging another version, update the version in identity.py, the build scripts, resource file, installer and documentation, and refresh the dependency pins and notices as needed.
