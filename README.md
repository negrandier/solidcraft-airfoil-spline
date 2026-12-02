# SolidCraft Airfoil & 3B Spline Studio

[SolidCraft](https://solidcraft.io/) için geliştirilmiş, **sıfır dış bağımlılıklı** (yalnızca Python 3 standart kütüphanesi + `solidcraft-cli`) yerel web uygulaması ve komut satırı aracıdır.

## Neler Yapabilir?

### 1. Airfoil & Camberline
- `.dat` airfoil dosyalarını (**Selig** ve **Lednicer** formatlarını otomatik tanır) SolidCraft'ın yerleşik `sketch.insert_airfoil` komutuyla kendi sketch'ine aktarır.
- Dosya yüklendikten sonra kullanıcıya tüm parametreleri canlı olarak seçme imkânı verir:
  - **Camberline yöntemi:**
    - `Dikey Orta Eğri (midpoint)`: $y_c(x) = \frac{y_{\text{üst}}(x) + y_{\text{alt}}(x)}{2}$
    - `İç Teğet Çember / Medial Axis (medial)`: Kalın ve yüksek kamburluklu kesitler için üst ve alt yüzeye aynı anda teğet çember merkezleri
  - **Yerleşim:** `chord` (mm), `plane` (`XY`/`XZ`/`YZ`), `pivot` (`0` LE / `0.25` c/4 / `1` TE), `at X/Y`, `angle` (°), `flip`
  - **Camberline ayarları:** nokta sayısı (`5–200`), dağılım (`cosine` / `uniform`), veter aralığı (`%x_start–%x_end`), çizim tipi (`fit` spline / `line` kırık çizgi), yardımcı veter çizgisi ve maks. kamburluk işareti
- Camberline'ı aynı düzlemde **ayrı bir sketch içine normal çizgi** olarak çizer.
- **Aerodinamik Özet Tablo** (maks. kamburluk, maks. kalınlık, TE açıklığı, yay uzunluğu, LE/TE eğim açıları) ve **CSV** koordinat çıktısı verir.

### 2. 3B Spline (Nokta Listesi)
- Yapıştırılan veya `.txt`/`.csv` olarak yüklenen 3B koordinat listesini **satır satır, tam verilen sırada** okur.
- Etkileşimli 3B önizlemede kontrol ettikten sonra SolidCraft'ta `sketch.create3d` + `sketch.spline3d` (veya kontrol noktalı / kırık çizgi) ile çizer.

---

## Kurulum ve Çalıştırma

### Gereksinimler
- **Python 3.9+** (`pip install` gerekmez — harici paket yoktur)
- **[SolidCraft](https://solidcraft.io/download/)** (masaüstü uygulaması veya `solidcraft-cli`)

### Başlatma
1. Repoyu indirin (**Code → Download ZIP** veya `git clone`).
2. Çalıştırın:
   - **Windows:** `baslat.bat` dosyasına çift tıklayın (veya terminalde `python app.py`)
   - **macOS / Linux:** `./baslat.sh` (veya terminalde `python3 app.py`)
3. Tarayıcınızda otomatik olarak `http://127.0.0.1:8765` açılır.

### SolidCraft Masaüstüne Canlı Çizim (Live MCP)
1. SolidCraft Desktop uygulamasını açın.
2. `Preferences → Assistant → Agents through MCP → Let AI agents connect` ayarını aktif edin.
3. Web arayüzündeki **SolidCraft'a Canlı Çiz (Live MCP)** butonuna tıklayın — çizimler açık pencerenizde anında oluşur.

### İsteğe Bağlı Komut Satırı Kullanımı
```bash
# Airfoil + Camberline etkileşimli terminal sihirbazı
python3 solidcraft_airfoil.py samples/naca3515.dat --interactive

# 3B Spline doğrudan .sc üretimi
python3 solidcraft_spline.py samples/example_points.txt --out spline.sc --preview spline.png
```
