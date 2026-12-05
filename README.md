# Extraction de rafales CR3

## Français

### But de l'application

Cette application permet d'extraire les images individuelles d'une rafale Canon enregistrée au format CR3. Elle propose une interface graphique Windows avec journal et progression, ainsi qu'une interface en ligne de commande.

L'application reconstruit un fichier CR3 valide pour chaque trame à partir du fichier source, puis utilise `rawpy` pour vérifier que chaque fichier reconstruit peut être décodé.

### Version de Python

Le projet est développé et testé avec **Python 3.15.2** sous Windows.

### Installation des dépendances

Depuis le dossier du projet :

```powershell
py -3.15 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install rawpy
```

Si l'environnement virtuel existe déjà, il suffit de l'activer puis d'installer la dépendance :

```powershell
.venv\Scripts\Activate.ps1
python -m pip install rawpy
```

`rawpy` utilise notamment NumPy. Celui-ci est installé automatiquement avec `rawpy`.

### Lancer depuis les sources

Interface graphique :

```powershell
python cr3_burst_gui.py
```

Interface en ligne de commande :

```powershell
python extract_cr3_burst.py "chemin\vers\rafale.CR3"
```

Le dossier de sortie par défaut est nommé `<nom_source>_frames` et est créé à côté du fichier source. Pour choisir explicitement le dossier de sortie :

```powershell
python extract_cr3_burst.py "chemin\vers\rafale.CR3" --output-dir "chemin\vers\sortie"
```

Le mode en ligne de commande crée un nouveau dossier de sortie. L'interface graphique écrit directement les fichiers dans un dossier existant que vous choisissez.

### Formats de sortie et limites connues

- Chaque trame est produite sous la forme d'un fichier **CR3** nommé `<nom_source>_<numéro>.CR3`, par exemple `rafale_1.CR3`, `rafale_2.CR3`.
- Le CLI place les résultats dans un dossier dédié, sans écraser un dossier déjà existant.
- L'interface graphique place les résultats à plat dans le dossier choisi et refuse toute extraction si un fichier de sortie existe déjà.
- Tous les fichiers CR3 sélectionnés dans l'interface graphique doivent se trouver dans le même dossier.
- Seuls les conteneurs Canon CR3 contenant exactement un `moov`, un `mdat` et les pistes `CRAW`, `CRAW`, `CRAW`, `CTMD` sont pris en charge.
- Le fichier doit contenir au moins deux trames et toutes les pistes doivent avoir le même nombre de trames.
- Les structures utilisant plusieurs boîtes `moov`/`mdat`, les fichiers tronqués, les échantillons chevauchants ou les variantes de pistes non prises en charge provoquent une erreur explicite.
- Aucun format image (JPEG, TIFF, PNG, etc.) ni fichier CSV/JSON n'est produit : la sortie est uniquement composée de fichiers CR3 reconstruits.
- Le décodage complet et la qualité finale dépendent des codecs RAW et des métadonnées pris en charge par `rawpy`.

### Reconstruire l'exécutable avec PyInstaller

Installer PyInstaller dans l'environnement virtuel :

```powershell
python -m pip install pyinstaller
```

Construire l'application graphique en un seul fichier Windows :

```powershell
python -m PyInstaller --onefile --windowed --collect-all rawpy --collect-all numpy cr3_burst_gui.py
```

L'exécutable est placé dans `dist\cr3_burst_gui.exe`.

Pour construire également la variante en ligne de commande :

```powershell
python -m PyInstaller --onefile --collect-all rawpy --collect-all numpy extract_cr3_burst.py
```

La variante CLI produit `dist\extract_cr3_burst.exe`.

ou créer un racourci windows  en adaptant le chemin vers votre dossier d'installation
cible : D:\VSCODE\ExtractionCR3\.venv\Scripts\python.exe "D:\VSCODE\ExtractionCR3\cr3_burst_gui.py"
dossier d'exécution : D:\VSCODE\ExtractionCR3

---

# CR3 Burst Extraction

## English

### Application purpose

This application extracts individual frames from a Canon burst recorded in CR3 format. It provides a Windows graphical interface with a log and progress indicator, as well as a command-line interface.

The application rebuilds one valid CR3 file per frame from the source file, then uses `rawpy` to verify that every rebuilt file can be decoded.

### Python version

The project is developed and tested with **Python 3.15.2** on Windows.

### Installing dependencies

From the project directory:

```powershell
py -3.15 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install rawpy
```

If the virtual environment already exists:

```powershell
.venv\Scripts\Activate.ps1
python -m pip install rawpy
```

`rawpy` uses NumPy in particular; NumPy is installed automatically with `rawpy`.

### Running from source

Graphical interface:

```powershell
python cr3_burst_gui.py
```

Command-line interface:

```powershell
python extract_cr3_burst.py "path\to\burst.CR3"
```

The default output directory is named `<source_name>_frames` and is created next to the source file. To select the output directory explicitly:

```powershell
python extract_cr3_burst.py "path\to\burst.CR3" --output-dir "path\to\output"
```

The CLI creates a new output directory. The graphical interface writes the files directly into an existing directory selected by the user.

### Output formats and known limitations

- Each frame is produced as a **CR3** file named `<source_name>_<number>.CR3`, for example `burst_1.CR3`, `burst_2.CR3`.
- The CLI places the results in a dedicated directory and never overwrites an existing directory.
- The graphical interface places the results flat in the selected directory and refuses extraction if an output file already exists.
- Every CR3 file selected in the graphical interface must come from the same directory.
- Only Canon CR3 containers containing exactly one `moov`, one `mdat`, and the `CRAW`, `CRAW`, `CRAW`, `CTMD` tracks are supported.
- The file must contain at least two frames, and every track must contain the same number of frames.
- Multiple `moov`/`mdat` boxes, truncated files, overlapping samples, and unsupported track variants produce explicit errors.
- No image format (JPEG, TIFF, PNG, etc.) or CSV/JSON file is produced: output consists exclusively of rebuilt CR3 files.
- Full decoding and final quality depend on the RAW codecs and metadata supported by `rawpy`.

### Rebuilding the executable with PyInstaller

Install PyInstaller in the virtual environment:

```powershell
python -m pip install pyinstaller
```

Build the graphical application as a single Windows executable:

```powershell
python -m PyInstaller --onefile --windowed --collect-all rawpy --collect-all numpy cr3_burst_gui.py
```

The executable is placed in `dist\cr3_burst_gui.exe`.

To build the command-line variant too:

```powershell
python -m PyInstaller --onefile --collect-all rawpy --collect-all numpy extract_cr3_burst.py
```

The CLI variant produces `dist\extract_cr3_burst.exe`.