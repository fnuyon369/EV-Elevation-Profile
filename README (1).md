# EV Field Test - Elevation Profiler

Aplikasi desktop Windows (portable) untuk menampilkan profil jarak dan elevasi dari link Google Maps / Google Earth.

## Build otomatis di GitHub
1. Push semua file ke repo GitHub (branch `main`).
2. Buka tab **Actions** > **Build Windows Portable EXE** > **Run workflow**.
3. Setelah selesai, unduh `EV_Elevation_Profiler-windows` di bagian **Artifacts**.

### Rilis dengan nomor versi
```
git tag v1.0.0
git push origin v1.0.0
```
Workflow akan membuat GitHub Release berisi `EV_Elevation_Profiler.exe`.

## Build manual (lokal)
Jalankan `build_portable.bat` di Windows dengan Python 3.10+.
