import queue
import re
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from extract_cr3_burst import extract_burst


class BurstExtractorApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Extraction de rafales CR3")
        self.root.minsize(680, 520)

        self.sources: list[Path] = []
        self.output_dir: Path | None = None
        self.events: queue.Queue = queue.Queue()
        self.running = False

        self._build_widgets()
        self.root.protocol("WM_DELETE_WINDOW", self._close_window)
        self.root.after(100, self._poll_events)

    def _build_widgets(self) -> None:
        main = ttk.Frame(self.root, padding=12)
        main.grid(row=0, column=0, sticky="nsew")
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(1, weight=1)

        ttk.Label(main, text="Rafales CR3 à extraire").grid(
            row=0, column=0, sticky="w"
        )
        self.select_sources_button = ttk.Button(
            main, text="Sélectionner des fichiers…", command=self._select_sources
        )
        self.select_sources_button.grid(row=0, column=1, padx=(8, 0), sticky="e")

        self.sources_list = tk.Listbox(main, height=6, exportselection=False)
        self.sources_list.grid(
            row=1, column=0, columnspan=2, sticky="nsew", pady=(6, 12)
        )

        ttk.Label(main, text="Dossier de sortie").grid(row=2, column=0, sticky="w")
        self.select_output_button = ttk.Button(
            main, text="Choisir le dossier…", command=self._select_output
        )
        self.select_output_button.grid(row=2, column=1, padx=(8, 0), sticky="e")
        self.output_label = ttk.Label(
            main, text="Aucun dossier choisi", wraplength=640
        )
        self.output_label.grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(4, 12)
        )

        self.start_button = ttk.Button(
            main, text="Lancer l’extraction", command=self._start_extraction
        )
        self.start_button.grid(row=4, column=0, columnspan=2, sticky="ew")

        self.status_var = tk.StringVar(value="En attente")
        ttk.Label(main, textvariable=self.status_var).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(12, 4)
        )
        self.progress = ttk.Progressbar(main, mode="determinate", maximum=100)
        self.progress.grid(row=6, column=0, columnspan=2, sticky="ew")

        ttk.Label(main, text="Journal").grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(12, 4)
        )
        self.log = scrolledtext.ScrolledText(main, height=8, state="disabled")
        self.log.grid(row=8, column=0, columnspan=2, sticky="nsew")
        main.rowconfigure(8, weight=1)

    def _select_sources(self) -> None:
        selected = filedialog.askopenfilenames(
            parent=self.root,
            title="Sélectionner une ou plusieurs rafales CR3",
            filetypes=[("Fichiers CR3", "*.CR3"), ("Tous les fichiers", "*.*")],
        )
        if not selected:
            return

        sources = [Path(path).resolve() for path in selected]
        parents = {path.parent for path in sources}
        if len(parents) != 1:
            self.sources = []
            self.sources_list.delete(0, tk.END)
            messagebox.showerror(
                "Dossiers différents",
                "Tous les fichiers CR3 doivent provenir du même dossier. "
                "Veuillez refaire la sélection depuis un seul dossier.",
                parent=self.root,
            )
            return

        self.sources = sources
        self.sources_list.delete(0, tk.END)
        for source in sources:
            self.sources_list.insert(tk.END, str(source))

    def _select_output(self) -> None:
        selected = filedialog.askdirectory(
            parent=self.root, title="Choisir le dossier de sortie", mustexist=True
        )
        if selected:
            self.output_dir = Path(selected).resolve()
            self.output_label.configure(text=str(self.output_dir))

    def _find_output_conflicts(self) -> list[Path]:
        if self.output_dir is None:
            return []

        source_stems = {source.stem.casefold() for source in self.sources}
        numeric_output = re.compile(r"^(.*)_(\d+)\.cr3$", re.IGNORECASE)
        conflicts = []
        for name in self.output_dir.iterdir():
            match = numeric_output.fullmatch(name.name)
            if match and match.group(1).casefold() in source_stems:
                conflicts.append(name)
        return conflicts

    def _start_extraction(self) -> None:
        if self.running:
            return
        if not self.sources:
            messagebox.showerror(
                "Aucune rafale",
                "Sélectionnez d’abord une ou plusieurs rafales CR3.",
                parent=self.root,
            )
            return
        if self.output_dir is None:
            messagebox.showerror(
                "Aucun dossier de sortie",
                "Choisissez d’abord un dossier de sortie.",
                parent=self.root,
            )
            return

        try:
            conflicts = self._find_output_conflicts()
        except OSError as exc:
            messagebox.showerror(
                "Dossier de sortie inaccessible",
                f"Impossible de vérifier le dossier de sortie : {exc}",
                parent=self.root,
            )
            return
        if conflicts:
            names = "\n".join(str(path) for path in conflicts)
            messagebox.showerror(
                "Fichiers de sortie déjà présents",
                "Aucun fichier ne sera écrasé. Choisissez un autre dossier ou "
                "déplacez/renommez les fichiers en conflit, puis réessayez:\n\n"
                + names,
                parent=self.root,
            )
            return

        self.running = True
        self._set_controls_enabled(False)
        self.progress.configure(maximum=100, value=0)
        self._append_log("Démarrage de l’extraction.")
        worker = threading.Thread(
            target=self._extract_selected,
            args=(tuple(self.sources), self.output_dir),
            daemon=True,
        )
        worker.start()

    def _extract_selected(
        self, sources: tuple[Path, ...], output_dir: Path
    ) -> None:
        extracted_count = 0
        errors: list[tuple[str, str]] = []

        for source_index, source in enumerate(sources, start=1):
            self.events.put(("source", source_index, len(sources), source.name))

            def report_progress(
                _source: Path, completed: int, total: int
            ) -> None:
                self.events.put(
                    ("progress", source_index, len(sources), source.name, completed, total)
                )

            try:
                outputs = extract_burst(
                    source,
                    output_dir,
                    progress_callback=report_progress,
                    flat_output=True,
                )
                extracted_count += len(outputs)
                self.events.put(("success", source.name, len(outputs)))
            except Exception as exc:
                message = f"{type(exc).__name__}: {exc}"
                errors.append((source.name, message))
                self.events.put(("error", source.name, message))

        self.events.put(("complete", extracted_count, errors))

    def _poll_events(self) -> None:
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break

            kind = event[0]
            if kind == "source":
                _, index, count, name = event
                self.status_var.set(f"Rafale {index}/{count} : {name}")
                self.progress.configure(maximum=100, value=0)
            elif kind == "progress":
                _, source_index, source_count, name, completed, total = event
                percent = completed * 100 / total
                self.progress.configure(maximum=100, value=percent)
                self.status_var.set(
                    f"Rafale {source_index}/{source_count} — {name} : "
                    f"image {completed}/{total}"
                )
            elif kind == "success":
                _, name, count = event
                self._append_log(f"{name} : {count} image(s) extraite(s).")
            elif kind == "error":
                _, name, message = event
                self._append_log(f"ERREUR — {name} : {message}")
            elif kind == "complete":
                _, extracted_count, errors = event
                self.running = False
                self._set_controls_enabled(True)
                if errors:
                    self.status_var.set(
                        f"Terminé : {extracted_count} image(s), "
                        f"{len(errors)} rafale(s) en erreur."
                    )
                    messagebox.showwarning(
                        "Extraction terminée avec des erreurs",
                        f"{extracted_count} image(s) extraite(s); "
                        f"{len(errors)} rafale(s) ont échoué. "
                        "Consultez le journal pour le détail.",
                        parent=self.root,
                    )
                else:
                    self.progress.configure(value=100)
                    self.status_var.set(
                        f"Terminé : {extracted_count} image(s) extraite(s)."
                    )
                    messagebox.showinfo(
                        "Extraction terminée",
                        f"{extracted_count} image(s) extraite(s) avec succès.",
                        parent=self.root,
                    )

        self.root.after(100, self._poll_events)

    def _append_log(self, message: str) -> None:
        self.log.configure(state="normal")
        self.log.insert(tk.END, message + "\n")
        self.log.see(tk.END)
        self.log.configure(state="disabled")

    def _set_controls_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self.select_sources_button.configure(state=state)
        self.select_output_button.configure(state=state)
        self.start_button.configure(state=state)

    def _close_window(self) -> None:
        if self.running:
            messagebox.showwarning(
                "Extraction en cours",
                "Attendez la fin de l’extraction avant de fermer cette fenêtre.",
                parent=self.root,
            )
            return
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    BurstExtractorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
