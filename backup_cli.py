"""
FoodBridge Enterprise Database Backup & Disaster Recovery CLI
Usage:
    python backup_cli.py --create [label]
    python backup_cli.py --list
    python backup_cli.py --verify <backup_id>
    python backup_cli.py --restore <backup_id>
"""

import sys
import os
import argparse
import asyncio
from dotenv import load_dotenv

load_dotenv()

from backup_restore_manager import BackupRestoreManager, BACKUP_ROOT

async def run_create(label: str = "manual"):
    print(f"\n==========================================")
    print(f"  FoodBridge Database Backup Generator   ")
    print(f"==========================================")
    print(f"Target Cluster: {os.getenv('MONGODB_URL', 'localhost').split('@')[-1].split('/')[0] if '@' in os.getenv('MONGODB_URL', '') else 'Local'}")
    print(f"Target Database: {os.getenv('DATABASE_NAME', 'food-bridge_db')}")
    print(f"Creating snapshot with label: '{label}'...")

    mgr = BackupRestoreManager()
    manifest = await mgr.create_backup(label=label)

    print(f"\n[SUCCESS] Backup Completed Successfully!")
    backup_id_val = str(manifest.get('backup_id', ''))
    print(f"  • Backup ID: {backup_id_val}")
    print(f"  • Output Directory: {os.path.join(BACKUP_ROOT, backup_id_val)}")
    print(f"  • Total Collections: {len(manifest.get('collections', {}))}")
    print(f"  • Total Documents: {manifest.get('total_documents')}")
    print(f"  • Compression: {manifest.get('compression')}")
    print(f"  • Encryption: {manifest.get('encryption')}")
    print(f"  • Archive Size: {manifest.get('archive_size_bytes', 0) / 1024:.2f} KB")
    print("==========================================\n")

def run_list():
    print(f"\n==========================================")
    print(f"  Available FoodBridge Database Backups  ")
    print(f"==========================================")
    print(f"Backup Root: {BACKUP_ROOT}\n")

    mgr = BackupRestoreManager()
    backups = mgr.list_backups()

    if not backups:
        print("  No backups found.")
    else:
        for b in backups:
            print(f"  ID: {b.get('backup_id')}")
            print(f"    Date: {b.get('created_at')}")
            print(f"    Docs: {b.get('total_documents')} | Collections: {b.get('collections_count')}")
            print(f"    Compression: {b.get('compression')} | Encryption: {b.get('encryption')}")
            print(f"    Verified: {b.get('checksum_valid')}")
            print("-" * 40)
    print("==========================================\n")

async def run_restore(backup_id: str):
    print(f"\n==========================================")
    print(f"  FoodBridge Disaster Recovery Restore   ")
    print(f"==========================================")
    print(f"Restoring from snapshot: {backup_id}")

    mgr = BackupRestoreManager()
    stats = await mgr.restore_backup(backup_id_or_path=backup_id)

    print(f"\n[SUCCESS] Database Restored Cleanly!")
    print(f"  • Documents Upserted: {stats.get('documents_upserted')}")
    print(f"  • Indexes Recreated: {stats.get('indexes_recreated')}")
    print("==========================================\n")

def main():
    parser = argparse.ArgumentParser(description="FoodBridge Database Backup & Disaster Recovery Utility")
    parser.add_argument("--create", nargs="?", const="manual_snapshot", help="Create a new database snapshot (optional label)")
    parser.add_argument("--list", action="store_true", help="List all existing snapshots and health status")
    parser.add_argument("--restore", type=str, help="Restore the database from a specified snapshot ID")

    args = parser.parse_args()

    if args.list:
        run_list()
    elif args.restore:
        asyncio.run(run_restore(args.restore))
    elif args.create:
        asyncio.run(run_create(args.create))
    else:
        # Default behavior when run directly: create a backup
        asyncio.run(run_create("one_click_snapshot"))

if __name__ == "__main__":
    main()
