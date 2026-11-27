"""API endpoints for Case management and evidence ingestion."""

from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.case import Case
from app.models.evidence import Evidence
from app.schemas.case import CaseCreate, CaseDetailResponse, CaseResponse, CaseUpdate
from app.schemas.evidence import EvidenceResponse
from app.services.file_validator import ValidationError
from app.services.ingestion import ingest_evidence_file

router = APIRouter()


@router.post(
    "/cases",
    response_model=CaseResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create Investigation Case",
)
def create_case(case_in: CaseCreate, db: Session = Depends(get_db)) -> Case:
    """Create a new investigation case."""
    # Generate auto case number if not supplied
    if not case_in.case_number:
        timestamp_str = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        case_in.case_number = f"CASE-{timestamp_str}"

    # Check for uniqueness
    existing = db.query(Case).filter(Case.case_number == case_in.case_number).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Case number '{case_in.case_number}' already exists.",
        )

    case = Case(
        case_number=case_in.case_number,
        case_name=case_in.case_name,
        description=case_in.description,
        status=case_in.status or "active",
    )
    db.add(case)
    db.commit()
    db.refresh(case)
    return case


@router.get(
    "/cases",
    response_model=List[CaseResponse],
    summary="List Investigation Cases",
)
def list_cases(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> List[dict]:
    """List all investigation cases with their respective evidence counts."""
    cases = db.query(Case).order_by(Case.created_at.desc()).offset(skip).limit(limit).all()
    results = []
    for c in cases:
        results.append(
            {
                "id": c.id,
                "case_number": c.case_number,
                "case_name": c.case_name,
                "description": c.description,
                "status": c.status,
                "created_at": c.created_at,
                "updated_at": c.updated_at,
                "evidence_count": len(c.evidence_items),
            }
        )
    return results


@router.get(
    "/cases/{case_id}",
    response_model=CaseDetailResponse,
    summary="Get Case Details",
)
def get_case(case_id: int, db: Session = Depends(get_db)) -> Case:
    """Retrieve detailed case information with all associated evidence."""
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation Case ID {case_id} not found.",
        )
    return case


@router.post(
    "/cases/{case_id}/evidence",
    response_model=EvidenceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload Single Evidence File",
)
def upload_evidence(
    case_id: int,
    file: UploadFile,
    source_device: Optional[str] = Form(None),
    acquisition_method: str = Form("manual_upload"),
    source_description: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> Evidence:
    """Upload and ingest a single digital evidence file into the specified case vault."""
    # Unwrap FastAPI Form object defaults if invoked directly in tests
    dev = source_device if isinstance(source_device, str) else None
    acq = acquisition_method if isinstance(acquisition_method, str) else "manual_upload"
    desc = source_description if isinstance(source_description, str) else None

    try:
        evidence = ingest_evidence_file(
            db=db,
            case_id=case_id,
            upload_file=file,
            source_device=dev,
            acquisition_method=acq,
            source_description=desc,
        )
        return evidence
    except ValidationError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Evidence ingestion failed: {str(e)}",
        )


@router.post(
    "/cases/{case_id}/evidence/bulk",
    response_model=List[EvidenceResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Upload Multiple Evidence Files",
)
def upload_evidence_bulk(
    case_id: int,
    files: List[UploadFile],
    source_device: Optional[str] = Form(None),
    acquisition_method: str = Form("bulk_upload"),
    source_description: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> List[Evidence]:
    """Upload and ingest multiple digital evidence files in a batch."""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No files provided in bulk upload request.",
        )

    # Unwrap FastAPI Form object defaults if invoked directly in tests
    dev = source_device if isinstance(source_device, str) else None
    acq = acquisition_method if isinstance(acquisition_method, str) else "bulk_upload"
    desc = source_description if isinstance(source_description, str) else None

    results = []
    errors = []

    for f in files:
        try:
            ev = ingest_evidence_file(
                db=db,
                case_id=case_id,
                upload_file=f,
                source_device=dev,
                acquisition_method=acq,
                source_description=desc,
            )
            results.append(ev)
        except Exception as e:
            errors.append(f"{f.filename}: {str(e)}")

    if errors and not results:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"All files failed validation: {'; '.join(errors)}",
        )

    return results


@router.get(
    "/cases/{case_id}/evidence",
    response_model=List[EvidenceResponse],
    summary="List Evidence Belonging to Case",
)
def list_case_evidence(case_id: int, db: Session = Depends(get_db)) -> List[Evidence]:
    """Retrieve all evidence registered under a case."""
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation Case ID {case_id} not found.",
        )
    return case.evidence_items
