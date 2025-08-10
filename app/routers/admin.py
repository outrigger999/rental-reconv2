import os
import glob
import logging
from typing import Dict, List, Set, Optional
from fastapi import APIRouter, Depends, HTTPException, Response
import json

# Set up logger
logger = logging.getLogger(__name__)
import logging
from datetime import datetime
from sqlalchemy.orm import Session
from pydantic import BaseModel
from ..database import get_db, Base, engine
from ..models.property import Property, PropertyImage, PropertyNote
from ..models.settings import Settings
from fastapi.responses import JSONResponse

router = APIRouter(
    prefix="",  # Prefix is handled in main.py
    tags=["admin"]
)

# Pydantic models for the cleanup API
class ImageIssue(BaseModel):
    filename: str
    path: str

class PropertyWithImageIssues(BaseModel):
    id: int
    address: str
    orphaned_images: List[ImageIssue] = []
    missing_images: List[ImageIssue] = []

class ImageIssuesResponse(BaseModel):
    total_orphaned: int
    total_missing: int
    properties: List[PropertyWithImageIssues]

class ImageRemovalRequest(BaseModel):
    property_id: int
    filenames: List[str]

class ImageRemovalResponse(BaseModel):
    removed: int
    failed: int
    messages: List[str]


@router.post("/reset-database")
def reset_database(db: Session = Depends(get_db)):
    """Clear all data from the database (testing purposes only)"""
    # Delete all records from all tables
    db.query(PropertyNote).delete()
    db.query(PropertyImage).delete()
    db.query(Property).delete()
    db.query(Settings).delete()
    db.commit()
    
    # Recreate all tables (will keep the structure but remove all data)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    
    return {"message": "Database has been reset successfully"}


def get_db_images() -> Dict[int, Set[str]]:
    """Get all image filenames from the database, organized by property_id with debug logging"""
    import logging
    logger = logging.getLogger(__name__)
    
    logger.info("Starting database image scan...")
    db_images = {}
    db = next(get_db())
    
    try:
        # Get all property images from the database
        logger.debug("Querying database for all property images...")
        property_images = db.query(PropertyImage).all()
        logger.info(f"Found {len(property_images)} image records in the database")
        
        # Group by property_id
        for image in property_images:
            if not hasattr(image, 'property_id') or not hasattr(image, 'filename'):
                logger.warning(f"Skipping invalid image record: {image}")
                continue
                
            if image.property_id not in db_images:
                db_images[image.property_id] = set()
                logger.debug(f"Found new property ID in database: {image.property_id}")
                
            db_images[image.property_id].add(image.filename)
            logger.debug(f"Added image to DB record: {image.filename} for property {image.property_id}")
        
        # Log summary
        total_images = sum(len(filenames) for filenames in db_images.values())
        logger.info(f"Database scan complete. Found {total_images} images across {len(db_images)} properties")
        
        # Log first few properties and their image counts for verification
        for i, (pid, filenames) in enumerate(db_images.items()):
            logger.debug(f"Property {pid}: {len(filenames)} images in database")
            if i >= 4:  # Limit to first 5 properties
                logger.debug("... and more properties")
                break
        
        return db_images
    
    except Exception as e:
        logger.error(f"Error querying database: {str(e)}", exc_info=True)
        return {}
    finally:
        db.close()


def get_filesystem_images() -> Dict[int, Dict[str, str]]:
    """Scan the filesystem for all property images with debug logging"""
    import logging
    from pathlib import Path
    
    logging.basicConfig(level=logging.DEBUG)
    logger = logging.getLogger(__name__)
    
    logger.info("Starting filesystem image scan...")
    fs_images = {}
    
    # Get the absolute path to the images directory
    try:
        # Get the directory where this script is located
        script_dir = Path(__file__).parent.parent  # Goes up from routers/ to app/
        base_path = script_dir / "static" / "images"
        base_path = base_path.resolve()  # Resolve any ../ or ./ in the path
        
        logger.info(f"Script directory: {script_dir}")
        logger.info(f"Resolved base images path: {base_path}")
        logger.info(f"Current working directory: {os.getcwd()}")
        
        # Check if directory exists
        if not base_path.exists():
            logger.error(f"Base images directory does not exist: {base_path}")
            # Try alternative path for debugging
            alt_path = Path("app/static/images").resolve()
            logger.info(f"Trying alternative path: {alt_path}")
            if alt_path.exists():
                base_path = alt_path
                logger.info(f"Using alternative path: {base_path}")
            else:
                return fs_images
    except Exception as e:
        logger.error(f"Error resolving base path: {e}", exc_info=True)
        return fs_images
    
    if not os.path.isdir(base_path):
        logger.error(f"Base images path is not a directory: {base_path}")
        return fs_images
    
    # Find all property directories
    try:
        property_dirs = list(base_path.glob("property_*"))
        property_dirs = [d for d in property_dirs if d.is_dir()]
        logger.info(f"Found {len(property_dirs)} property directories in {base_path}")
        
        # Log all found directories for debugging
        if not property_dirs:
            logger.warning(f"No property directories found in: {base_path}")
            # List all items in the directory to help with debugging
            try:
                items = list(base_path.iterdir())
                logger.info(f"Contents of {base_path}:")
                for item in items:
                    logger.info(f"  - {item.name} (dir: {item.is_dir()})")
            except Exception as e:
                logger.error(f"Error listing directory contents: {e}")
    except Exception as e:
        logger.error(f"Error finding property directories: {e}", exc_info=True)
        return fs_images
    
    for prop_dir in property_dirs:
        try:
            # Extract property_id from directory name
            dir_name = os.path.basename(prop_dir)
            try:
                property_id = int(dir_name.split('_')[1])
                logger.debug(f"Processing property directory: {dir_name} (ID: {property_id})")
            except (ValueError, IndexError) as e:
                logger.warning(f"Skipping invalid property directory: {dir_name} - {str(e)}")
                continue
            
            # Initialize dict for this property
            if property_id not in fs_images:
                fs_images[property_id] = {}
            
            # Find all image files in this property directory
            image_files = []
            for ext in ['*.jpg', '*.jpeg', '*.png', '*.webp', '*.JPG', '*.JPEG', '*.PNG', '*.WEBP']:
                pattern = os.path.join(prop_dir, ext)
                found = glob.glob(pattern)
                if found:
                    logger.debug(f"Found {len(found)} {ext} files in {dir_name}")
                    image_files.extend(found)
            
            # Add to dictionary
            for image_path in image_files:
                filename = os.path.basename(image_path)
                fs_images[property_id][filename] = image_path
                logger.debug(f"Added image: {filename} for property {property_id}")
                
        except Exception as e:
            logger.error(f"Error processing directory {prop_dir}: {str(e)}", exc_info=True)
    
    # Log summary
    total_images = sum(len(images) for images in fs_images.values())
    logger.info(f"Filesystem scan complete. Found {total_images} images across {len(fs_images)} properties")
    
    # Log first few properties and their image counts for verification
    for i, (pid, images) in enumerate(fs_images.items()):
        logger.debug(f"Property {pid}: {len(images)} images")
        if i >= 4:  # Limit to first 5 properties
            logger.debug("... and more properties")
            break
    
    return fs_images


def find_image_issues(db_images: Dict[int, Set[str]], fs_images: Dict[int, Dict[str, str]]) -> ImageIssuesResponse:
    """Find image issues including both orphaned and missing images"""
    from collections import defaultdict
    
    # Get property addresses for display
    db = next(get_db())
    properties = db.query(Property).filter(Property.id.in_(db_images.keys())).all()
    property_addresses = {prop.id: prop.address for prop in properties}
    db.close()
    
    result = ImageIssuesResponse(total_orphaned=0, total_missing=0, properties=[])
    property_issues = {}
    
    # 1. Find orphaned images (in filesystem but not in database)
    for prop_id, files in fs_images.items():
        if prop_id not in property_issues:
            property_issues[prop_id] = {
                'orphaned': [],
                'missing': []
            }
            
        if prop_id not in db_images:
            # All files in this directory are orphaned
            orphaned = [ImageIssue(filename=f, path=path) for f, path in files.items()]
            property_issues[prop_id]['orphaned'] = orphaned
            result.total_orphaned += len(orphaned)
        else:
            # Check each file in this directory
            orphaned = []
            for filename, path in files.items():
                if filename not in db_images[prop_id]:
                    orphaned.append(ImageIssue(filename=filename, path=path))
            
            if orphaned:
                property_issues[prop_id]['orphaned'] = orphaned
                result.total_orphaned += len(orphaned)
    
    # 2. Find missing images (in database but not in filesystem)
    for prop_id, db_filenames in db_images.items():
        if prop_id not in property_issues:
            property_issues[prop_id] = {
                'orphaned': [],
                'missing': []
            }
            
        if prop_id not in fs_images:
            # All database records for this property are missing files
            missing = [ImageIssue(filename=f, path=f"property_{prop_id}/{f}") for f in db_filenames]
            property_issues[prop_id]['missing'] = missing
            result.total_missing += len(missing)
        else:
            # Check each file in database
            missing = []
            for filename in db_filenames:
                if filename not in fs_images[prop_id]:
                    missing.append(ImageIssue(filename=filename, path=f"property_{prop_id}/{filename}"))
            
            if missing:
                property_issues[prop_id]['missing'] = missing
                result.total_missing += len(missing)
    
    # Convert to response format
    for prop_id, issues in property_issues.items():
        # Skip None or invalid property IDs
        if prop_id is None or not isinstance(prop_id, int):
            logger.warning(f"Skipping property with invalid ID: {prop_id}")
            continue
            
        if issues['orphaned'] or issues['missing']:
            try:
                result.properties.append(PropertyWithImageIssues(
                    id=prop_id,
                    address=property_addresses.get(prop_id, f"Unknown Address (ID: {prop_id})"),
                    orphaned_images=issues['orphaned'],
                    missing_images=issues['missing']
                ))
            except Exception as e:
                logger.error(f"Error creating PropertyWithImageIssues for property {prop_id}: {str(e)}")
    
    return result


@router.get("/cleanup/scan-images", response_model=ImageIssuesResponse)
def scan_image_issues(db: Session = Depends(get_db)):
    """Scan for image issues (orphaned and missing images)"""
    # Get images from database and filesystem
    db_images = get_db_images()
    fs_images = get_filesystem_images()
    
    # Find image issues
    issues = find_image_issues(db_images, fs_images)
    
    return issues
    
    # Sort properties by ID
    properties.sort(key=lambda p: p.id)
    
    return OrphanedImagesResponse(
        total_orphaned=total_orphaned,
        properties=properties
    )


@router.post("/cleanup/remove-images", response_model=ImageRemovalResponse)
def remove_orphaned_images(request: ImageRemovalRequest):
    """Remove specified orphaned images for a property"""
    # Validate property exists on filesystem
    property_dir = os.path.abspath(f"app/static/images/property_{request.property_id}")
    if not os.path.exists(property_dir):
        raise HTTPException(status_code=404, detail=f"Property directory not found for ID: {request.property_id}")
    
    # Get database images for this property to ensure we only remove orphaned images
    db_images = get_db_images()
    property_db_images = db_images.get(request.property_id, set())
    
    removed = 0
    failed = 0
    messages = []
    
    for filename in request.filenames:
        # Safety check: Ensure file is not in the database (we only remove orphaned images)
        if filename in property_db_images:
            messages.append(f"Skipped {filename}: image exists in database")
            failed += 1
            continue
            
        # Check that file exists and is within the property directory (prevent path traversal)
        file_path = os.path.join(property_dir, filename)
        if not os.path.normpath(file_path).startswith(os.path.normpath(property_dir)):
            messages.append(f"Security error: Invalid path for {filename}")
            failed += 1
            continue
            
        # Remove the file
        try:
            if os.path.exists(file_path):
                os.remove(file_path)
                removed += 1
                messages.append(f"Successfully removed {filename}")
            else:
                messages.append(f"File not found: {filename}")
                failed += 1
        except Exception as e:
            messages.append(f"Error removing {filename}: {str(e)}")
            failed += 1
    
    return ImageRemovalResponse(
        removed=removed,
        failed=failed,
        messages=messages
    )


@router.delete("/cleanup/remove-missing-images", response_model=ImageRemovalResponse)
def remove_missing_images():
    """Remove database records for images that don't exist on the filesystem"""
    from sqlalchemy import and_
    
    db = next(get_db())
    removed = 0
    failed = 0
    messages = []
    
    try:
        # Get all property images from the database
        all_images = db.query(PropertyImage).all()
        
        for image in all_images:
            try:
                # Build the expected filesystem path
                if image.property_id:
                    prop_dir = os.path.join("app", "static", "images", f"property_{image.property_id}")
                else:
                    prop_dir = os.path.join("app", "static", "images", "temp")
                
                filepath = os.path.join(prop_dir, image.filename)
                
                # Check if file exists
                if not os.path.exists(filepath):
                    # File is missing, delete the database record
                    db.delete(image)
                    removed += 1
                    messages.append(f"Removed database record for missing file: {filepath}")
            except Exception as e:
                failed += 1
                messages.append(f"Error processing {image.filename}: {str(e)}")
        
        # Commit all changes
        db.commit()
        
    except Exception as e:
        db.rollback()
        failed += 1
        messages.append(f"Database error: {str(e)}")
    finally:
        db.close()
    
    return ImageRemovalResponse(
        removed=removed,
        failed=failed,
        messages=messages
    )


@router.get("/debug/image-detection")
async def debug_image_detection():
    """Debug endpoint to test image detection functions"""
    # Configure logging to capture output
    log_output = []
    
    class LogCaptureHandler(logging.Handler):
        def emit(self, record):
            log_entry = self.format(record)
            log_output.append(f"[{record.levelname}] {log_entry}")
    
    # Get root logger and add our handler
    root_logger = logging.getLogger()
    
    # Remove existing handlers to avoid duplicate logs
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)
    
    # Add our custom handler
    log_handler = LogCaptureHandler()
    log_handler.setLevel(logging.DEBUG)
    formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
    log_handler.setFormatter(formatter)
    root_logger.addHandler(log_handler)
    root_logger.setLevel(logging.DEBUG)
    
    logger = logging.getLogger(__name__)
    
    try:
        logger.info("=== Starting debug image detection ===")
        
        # Run the detection functions
        logger.info("Scanning database for images...")
        db_images = get_db_images()
        
        logger.info("Scanning filesystem for images...")
        fs_images = get_filesystem_images()
        
        # Find orphaned and missing images
        logger.info("Finding orphaned images...")
        orphaned = find_orphaned_images(db_images, fs_images)
        
        # Prepare response data
        response_data = {
            "timestamp": datetime.utcnow().isoformat(),
            "database_images": {
                "total_properties": len(db_images),
                "total_images": sum(len(imgs) for imgs in db_images.values()),
                "sample_properties": {k: list(v)[:3] for k, v in list(db_images.items())[:3]}
            },
            "filesystem_images": {
                "total_properties": len(fs_images),
                "total_images": sum(len(imgs) for imgs in fs_images.values()),
                "sample_properties": {k: list(v.keys())[:3] for k, v in list(fs_images.items())[:3]}
            },
            "orphaned_images": {
                "total_properties": len(orphaned),
                "total_images": sum(len(imgs) for imgs in orphaned.values()),
                "sample_properties": {k: list(v.keys())[:3] for k, v in list(orphaned.items())[:3]
                                     if k in fs_images}  # Only include properties that exist in filesystem
            },
            "logs": log_output
        }
        
        logger.info("Debug scan complete")
        
        # Return pretty-printed JSON
        return JSONResponse(
            content=response_data,
            media_type="application/json"
        )
        
    except Exception as e:
        logger.error(f"Error in debug endpoint: {str(e)}", exc_info=True)
        return JSONResponse(
            status_code=500,
            content={"error": str(e), "logs": log_output}
        )
    finally:
        # Clean up the handler
        root_logger.removeHandler(log_handler)
        
        # Restore default logging
        logging.basicConfig(level=logging.INFO)
        logger = logging.getLogger(__name__)
