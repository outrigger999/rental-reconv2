#!/usr/bin/env python
"""
Image Cleanup Utility for Rental Recon

This script identifies and optionally removes "orphaned" images - 
images that exist on disk but do not have corresponding entries in the database.

Usage: python -m scripts.cleanup_orphaned_images [--dry-run] [--auto-remove]
"""

import os
import sys
import glob
import argparse
from pathlib import Path
from typing import List, Dict, Set, Tuple
import logging

# Add the parent directory to sys.path to allow imports from app
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from sqlalchemy.orm import Session
from app.database import get_db, engine, SessionLocal
from app.models.property import PropertyImage, Property

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

def get_db_images() -> Dict[int, Set[str]]:
    """
    Get all image filenames from the database, organized by property_id
    
    Returns:
        Dict mapping property_id to set of filenames in the database
    """
    db_images = {}
    db = SessionLocal()
    try:
        # Get all property images from the database
        property_images = db.query(PropertyImage).all()
        
        # Group by property_id
        for image in property_images:
            if image.property_id not in db_images:
                db_images[image.property_id] = set()
            db_images[image.property_id].add(image.filename)
        
        logger.info(f"Found {len(property_images)} total images in database across {len(db_images)} properties")
        return db_images
    
    finally:
        db.close()

def get_filesystem_images() -> Dict[int, Dict[str, str]]:
    """
    Scan the filesystem for all property images
    
    Returns:
        Dict mapping property_id to dict of {filename: full_path}
    """
    fs_images = {}
    base_path = os.path.abspath("app/static/images")
    
    # Check if directory exists
    if not os.path.exists(base_path):
        logger.warning(f"Image directory {base_path} does not exist")
        return fs_images
    
    # Find all property directories
    property_dirs = glob.glob(os.path.join(base_path, "property_*"))
    
    for prop_dir in property_dirs:
        try:
            # Extract property_id from directory name
            property_id = int(os.path.basename(prop_dir).split('_')[1])
            
            # Initialize dict for this property
            if property_id not in fs_images:
                fs_images[property_id] = {}
            
            # Find all image files in this property directory
            image_files = []
            for ext in ['*.jpg', '*.jpeg', '*.png', '*.webp']:
                image_files.extend(glob.glob(os.path.join(prop_dir, ext)))
                image_files.extend(glob.glob(os.path.join(prop_dir, ext.upper())))
            
            # Add to dictionary
            for image_path in image_files:
                filename = os.path.basename(image_path)
                fs_images[property_id][filename] = image_path
                
        except (ValueError, IndexError):
            logger.warning(f"Invalid property directory: {prop_dir}")
    
    # Count total images found
    total_images = sum(len(files) for files in fs_images.values())
    logger.info(f"Found {total_images} total images on filesystem across {len(fs_images)} properties")
    
    return fs_images

def find_orphaned_images(db_images: Dict[int, Set[str]], fs_images: Dict[int, Dict[str, str]]) -> Dict[int, Dict[str, str]]:
    """
    Find images that exist on filesystem but not in database
    
    Args:
        db_images: Dict mapping property_id to set of filenames in database
        fs_images: Dict mapping property_id to dict of {filename: full_path}
        
    Returns:
        Dict mapping property_id to dict of orphaned {filename: full_path}
    """
    orphaned_images = {}
    
    # Check each property
    for property_id, fs_files in fs_images.items():
        # Get database files for this property (empty set if property doesn't exist in db)
        db_files = db_images.get(property_id, set())
        
        # Find files in filesystem but not in database
        for filename, filepath in fs_files.items():
            if filename not in db_files:
                if property_id not in orphaned_images:
                    orphaned_images[property_id] = {}
                orphaned_images[property_id][filename] = filepath
    
    # Count total orphaned images
    total_orphaned = sum(len(files) for files in orphaned_images.values())
    logger.info(f"Found {total_orphaned} orphaned images across {len(orphaned_images)} properties")
    
    return orphaned_images

def get_property_address(property_id: int, db: Session) -> str:
    """Get a property address from its ID for display purposes"""
    property = db.query(Property).filter(Property.id == property_id).first()
    if property:
        return property.address
    return "Unknown Address"

def remove_images(orphaned_images: Dict[int, Dict[str, str]], auto_remove: bool = False) -> int:
    """
    Remove orphaned images after confirmation
    
    Args:
        orphaned_images: Dict mapping property_id to dict of orphaned {filename: full_path}
        auto_remove: If True, remove without prompting
        
    Returns:
        Number of images removed
    """
    if not orphaned_images:
        logger.info("No orphaned images to remove")
        return 0
    
    removed_count = 0
    
    # Open a database connection for property addresses
    db = SessionLocal()
    
    try:
        for property_id, images in sorted(orphaned_images.items()):
            address = get_property_address(property_id, db)
            print(f"\nProperty #{property_id} ({address}):")
            
            for i, (filename, filepath) in enumerate(images.items(), 1):
                print(f"  {i}. {filename}")
            
            if auto_remove:
                choice = "a"  # Auto-remove all
            else:
                print("\nOptions:")
                print("  [number] - Remove specific image (e.g., '1')")
                print("  a - Remove ALL images for this property")
                print("  s - Skip this property")
                print("  q - Quit")
                choice = input("\nEnter choice: ").strip().lower()
            
            if choice == "q":
                print("Exiting...")
                break
            
            if choice == "s":
                print(f"Skipping property #{property_id}")
                continue
                
            if choice == "a":
                # Remove all orphaned images for this property
                for filename, filepath in images.items():
                    try:
                        os.remove(filepath)
                        print(f"Removed: {filepath}")
                        removed_count += 1
                    except Exception as e:
                        print(f"Error removing {filepath}: {str(e)}")
            
            elif choice.isdigit() and 1 <= int(choice) <= len(images):
                # Remove specific image
                filename, filepath = list(images.items())[int(choice) - 1]
                try:
                    os.remove(filepath)
                    print(f"Removed: {filepath}")
                    removed_count += 1
                except Exception as e:
                    print(f"Error removing {filepath}: {str(e)}")
    
    finally:
        db.close()
    
    return removed_count

def main():
    parser = argparse.ArgumentParser(description="Identify and remove orphaned images")
    parser.add_argument("--dry-run", action="store_true", help="Only identify orphaned images without removing")
    parser.add_argument("--auto-remove", action="store_true", help="Automatically remove all orphaned images without prompting")
    args = parser.parse_args()
    
    print("=" * 80)
    print("RENTAL RECON IMAGE CLEANUP UTILITY")
    print("=" * 80)
    print("This utility will identify and help you remove 'orphaned' images -")
    print("images that exist on disk but do not have corresponding database entries.")
    print("=" * 80)
    
    # Step 1: Get images from database
    print("\nStep 1: Getting images from database...")
    db_images = get_db_images()
    
    # Step 2: Get images from filesystem
    print("\nStep 2: Scanning filesystem for images...")
    fs_images = get_filesystem_images()
    
    # Step 3: Find orphaned images
    print("\nStep 3: Identifying orphaned images...")
    orphaned_images = find_orphaned_images(db_images, fs_images)
    
    # Step 4: Show results
    total_orphaned = sum(len(files) for files in orphaned_images.values())
    print("\nResults:")
    print(f"Found {total_orphaned} orphaned images across {len(orphaned_images)} properties")
    
    # Exit if dry run
    if args.dry_run:
        print("\nDRY RUN: No images will be removed.")
        if total_orphaned > 0:
            print("Run again without --dry-run to remove orphaned images.")
        return
    
    # Step 5: Remove orphaned images
    if total_orphaned > 0:
        print("\nStep 4: Removing orphaned images...")
        removed_count = remove_images(orphaned_images, args.auto_remove)
        print(f"\nCompleted! Removed {removed_count} orphaned images.")
    else:
        print("\nNo orphaned images found. Your database and filesystem are in sync!")

if __name__ == "__main__":
    main()
