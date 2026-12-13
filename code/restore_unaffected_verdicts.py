"""Restore genuine archived judgments when replay leaves the decision unchanged."""
import argparse
from fairshare.replay import restore_unaffected_judgments


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--original-audit", required=True)
    parser.add_argument("--checkpoint-dir", required=True)
    parser.add_argument("--trace-dir", required=True)
    args = parser.parse_args()
    restored = restore_unaffected_judgments(args.original_audit, args.checkpoint_dir, args.trace_dir)
    print(f"restored_genuine_verdicts={len(restored)} cases={','.join(restored) or 'none'}")


if __name__ == "__main__":
    main()
