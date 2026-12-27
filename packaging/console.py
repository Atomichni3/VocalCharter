"""PyInstaller console entry point."""
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from vocalcharter.cli import main
    raise SystemExit(main())
