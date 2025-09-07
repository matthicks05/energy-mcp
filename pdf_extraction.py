#!/usr/bin/env python3
"""
PDF Extraction Module for Energy Documents

This module provides functionality to extract structured information from
energy bills and Electricity Facts Labels (EFL) using multiple extraction
methods including text parsing and OCR.
"""

import io
import json
import re
from datetime import datetime
from decimal import Decimal
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from pathlib import Path

# Optional imports with fallbacks
try:
    import pdfplumber
    HAS_PDFPLUMBER = True
except ImportError:
    HAS_PDFPLUMBER = False

try:
    import fitz  # PyMuPDF
    HAS_PYMUPDF = True
except ImportError:
    HAS_PYMUPDF = False

try:
    import pytesseract
    from PIL import Image
    import cv2
    import numpy as np
    HAS_OCR = True
except ImportError:
    HAS_OCR = False


@dataclass
class ExtractionResult:
    """Structured result from PDF extraction."""
    # Core energy data
    esiid: Optional[str] = None
    utility_company: Optional[str] = None
    plan_name: Optional[str] = None

    # Usage and billing (for bills only)
    total_kwh_used: Optional[Decimal] = None
    total_charges: Optional[Decimal] = None
    billing_period_start: Optional[str] = None
    billing_period_end: Optional[str] = None

    # Rate structure (primary goal for both document types)
    base_rate: Optional[Decimal] = None  # cents per kWh
    service_charge: Optional[Decimal] = None
    rate_tiers: List[Dict[str, Decimal]] = field(default_factory=list)  # For tiered pricing

    # Document classification
    document_type: Optional[str] = None  # "electric_bill", "facts_sheet", "unknown"

    # Metadata
    confidence_scores: Dict[str, float] = field(default_factory=dict)
    raw_text: str = ""
    extraction_method: str = "text"  # "text", "ocr", or "hybrid"
    
    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        result = {}
        for key, value in self.__dict__.items():
            if isinstance(value, Decimal):
                result[key] = float(value)
            elif key == 'confidence_scores':
                result[key] = dict(value)
            else:
                result[key] = value
        return result
    
    def calculate_overall_confidence(self) -> float:
        """Calculate overall confidence score."""
        if not self.confidence_scores:
            return 0.0
        
        scores = list(self.confidence_scores.values())
        # Filter out error scores
        valid_scores = [s for s in scores if s > 0]
        
        if not valid_scores:
            return 0.0
        
        # Weight important fields more heavily
        weighted_scores = []
        for field, score in self.confidence_scores.items():
            if field in ['esiid', 'total_kwh_used', 'total_charges']:
                weighted_scores.extend([score] * 2)  # Double weight
            else:
                weighted_scores.append(score)
        
        overall = sum(weighted_scores) / len(weighted_scores)
        self.confidence_scores['overall'] = overall
        return overall


class EnergyBillProcessor:
    """Process energy bills and extract structured information."""
    
    def __init__(self):
        # Regex patterns for extraction
        self.esiid_pattern = re.compile(r'\b\d{17,22}\b')  # ESIID format

        # Rate patterns (primary focus)
        self.rate_pattern = re.compile(r'(?:Rate|Price):\s*(\d+\.\d+)¢?\s*(?:per\s*)?kWh', re.IGNORECASE)
        self.rate_pattern_alt = re.compile(r'(\d+\.\d+)\s*¢\s*per\s*kWh', re.IGNORECASE)
        self.energy_charge_rate_pattern = re.compile(r'Energy Charge.*?(\d+\.\d+)\s*¢?\s*(?:per\s*)?kWh', re.IGNORECASE)

        # Usage patterns (for bills only)
        self.kwh_usage_pattern = re.compile(r'(\d+(?:,\d{3})*(?:\.\d+)?)\s*kWh', re.IGNORECASE)
        self.energy_charge_usage_pattern = re.compile(r'Energy Charge\s+(\d+(?:,\d{3})*(?:\.\d+)?)', re.IGNORECASE)

        # Amount patterns
        self.amount_pattern = re.compile(r'\$(\d+(?:,\d{3})*(?:\.\d{2})?)')

        # Utility company patterns
        self.utility_patterns = {
            'Oncor': re.compile(r'Oncor', re.IGNORECASE),
            'Centerpoint': re.compile(r'Center\s*Point|CenterPoint', re.IGNORECASE),
            'AEP': re.compile(r'AEP|American Electric Power', re.IGNORECASE),
            'TNMP': re.compile(r'TNMP|Texas-New Mexico Power', re.IGNORECASE)
        }

        # Document type indicators
        self.facts_sheet_indicators = [
            re.compile(r'Electricity Facts Label', re.IGNORECASE),
            re.compile(r'Average Monthly Use', re.IGNORECASE),
            re.compile(r'Average price per kWh', re.IGNORECASE),
            re.compile(r'EFL', re.IGNORECASE)
        ]

        self.bill_indicators = [
            re.compile(r'Energy Charge', re.IGNORECASE),
            re.compile(r'Total Amount Due', re.IGNORECASE),
            re.compile(r'Previous Balance', re.IGNORECASE),
            re.compile(r'Billing Period', re.IGNORECASE),
            re.compile(r'Service Period', re.IGNORECASE)
        ]

        # Billing period patterns
        self.billing_period_pattern = re.compile(
            r'(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\s*(?:to|through|-)\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})',
            re.IGNORECASE
        )
    
    def check_dependencies(self) -> Dict[str, bool]:
        """Check which PDF processing libraries are available."""
        return {
            'pdfplumber': HAS_PDFPLUMBER,
            'pymupdf': HAS_PYMUPDF,
            'ocr': HAS_OCR
        }
    
    def extract_text_from_pdf(self, pdf_path: str) -> str:
        """Extract text from PDF using available libraries."""
        if not Path(pdf_path).exists():
            raise FileNotFoundError(f"PDF file not found: {pdf_path}")
        
        text = ""
        
        # Try pdfplumber first (best for text-based PDFs)
        if HAS_PDFPLUMBER:
            try:
                with pdfplumber.open(pdf_path) as pdf:
                    for page in pdf.pages:
                        page_text = page.extract_text()
                        if page_text:
                            text += page_text + "\n"
                
                if text.strip():
                    return text
            except Exception as e:
                print(f"pdfplumber extraction failed: {e}")
        
        # Fallback to PyMuPDF
        if HAS_PYMUPDF:
            try:
                doc = fitz.open(pdf_path)
                for page_num in range(doc.page_count):
                    page = doc[page_num]
                    text += page.get_text() + "\n"
                doc.close()
                
                if text.strip():
                    return text
            except Exception as e:
                print(f"PyMuPDF extraction failed: {e}")
        
        # Last resort: OCR
        if HAS_OCR:
            try:
                return self.extract_text_with_ocr(pdf_path)
            except Exception as e:
                print(f"OCR extraction failed: {e}")
        
        raise RuntimeError("No PDF processing libraries available or all extraction methods failed")
    
    def extract_text_with_ocr(self, pdf_path: str) -> str:
        """Extract text using OCR as fallback."""
        if not HAS_OCR or not HAS_PYMUPDF:
            raise RuntimeError("OCR dependencies not available")
        
        text = ""
        doc = fitz.open(pdf_path)
        
        for page_num in range(doc.page_count):
            page = doc[page_num]
            
            # Convert page to image
            mat = fitz.Matrix(2, 2)  # 2x zoom for better OCR
            pix = page.get_pixmap(matrix=mat)
            img_data = pix.tobytes("png")
            
            # Convert to PIL Image
            image = Image.open(io.BytesIO(img_data))
            
            # Convert to numpy array for OpenCV processing
            img_array = np.array(image)
            
            # Preprocess image for better OCR
            if len(img_array.shape) == 3:
                gray = cv2.cvtColor(img_array, cv2.COLOR_RGB2GRAY)
            else:
                gray = img_array
            
            # Apply image processing to improve OCR
            gray = cv2.medianBlur(gray, 3)
            gray = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
            
            # OCR the processed image
            page_text = pytesseract.image_to_string(gray)
            text += page_text + "\n"
        
        doc.close()
        return text

    def classify_document(self, text: str) -> str:
        """Classify document type based on content."""
        facts_score = 0
        bill_score = 0

        # Check for facts sheet indicators
        for pattern in self.facts_sheet_indicators:
            if pattern.search(text):
                facts_score += 1

        # Check for bill indicators
        for pattern in self.bill_indicators:
            if pattern.search(text):
                bill_score += 1

        # Additional scoring based on content patterns
        if 'Average Monthly Use' in text and 'kWh' in text:
            facts_score += 2  # Strong indicator of EFL

        if 'Energy Charge' in text and re.search(r'\d+(?:,\d{3})*(?:\.\d+)?\s+\d+\.\d+', text):
            bill_score += 2  # Energy charge with usage and rate pattern

        if facts_score > bill_score:
            return "facts_sheet"
        elif bill_score > facts_score:
            return "electric_bill"
        else:
            return "unknown"

    def extract_rate_structure(self, text: str, document_type: str) -> Tuple[Optional[Decimal], List[Dict[str, Decimal]]]:
        """Extract rate structure based on document type."""
        base_rate = None
        rate_tiers = []

        if document_type == "facts_sheet":
            # For EFL, look for tiered pricing structure
            efl_rate_pattern = re.compile(
                r'Average Monthly Use.*?(\d+)\s*kWh.*?(\d+\.\d+)¢/kWh.*?(\d+)\s*kWh.*?(\d+\.\d+)¢/kWh.*?(\d+)\s*kWh.*?(\d+\.\d+)¢/kWh',
                re.IGNORECASE | re.DOTALL
            )
            efl_match = efl_rate_pattern.search(text)
            if efl_match:
                # Extract tiered rates
                usage1, rate1, usage2, rate2, usage3, rate3 = efl_match.groups()
                rate_tiers = [
                    {"usage_kwh": Decimal(usage1), "rate_cents_per_kwh": Decimal(rate1)},
                    {"usage_kwh": Decimal(usage2), "rate_cents_per_kwh": Decimal(rate2)},
                    {"usage_kwh": Decimal(usage3), "rate_cents_per_kwh": Decimal(rate3)}
                ]
                # Use middle tier as base rate
                base_rate = Decimal(rate2)

            # Also look for simple rate patterns in EFL
            if not base_rate:
                simple_rate_pattern = re.compile(r'(\d+\.\d+)¢/kWh', re.IGNORECASE)
                rate_matches = simple_rate_pattern.findall(text)
                if rate_matches:
                    # Take the first rate found
                    base_rate = Decimal(rate_matches[0])

        elif document_type == "electric_bill":
            # For bills, look for actual energy charge rate
            energy_rate_matches = self.energy_charge_rate_pattern.findall(text)
            if energy_rate_matches:
                base_rate = Decimal(energy_rate_matches[0])

            # Fallback to general rate patterns
            if not base_rate:
                rate_matches = self.rate_pattern.findall(text)
                if not rate_matches:
                    rate_matches = self.rate_pattern_alt.findall(text)

                if rate_matches:
                    base_rate = Decimal(rate_matches[0])

        return base_rate, rate_tiers

    def extract_information(self, text: str) -> ExtractionResult:
        """Extract structured information from text based on document type."""
        result = ExtractionResult()
        result.raw_text = text

        # First, classify the document type
        result.document_type = self.classify_document(text)

        # Extract ESIID (common to both document types)
        esiid_matches = self.esiid_pattern.findall(text)
        if esiid_matches:
            # Take the longest match (most likely to be ESIID)
            result.esiid = max(esiid_matches, key=len)
            result.confidence_scores['esiid'] = 0.9

        # Extract utility company (common to both document types)
        for utility, pattern in self.utility_patterns.items():
            if pattern.search(text):
                result.utility_company = utility
                result.confidence_scores['utility_company'] = 0.8
                break

        # Extract rate structure (primary goal for both document types)
        base_rate, rate_tiers = self.extract_rate_structure(text, result.document_type)
        if base_rate:
            result.base_rate = base_rate
            result.confidence_scores['base_rate'] = 0.8
        if rate_tiers:
            result.rate_tiers = rate_tiers
            result.confidence_scores['rate_tiers'] = 0.7

        # Extract usage and billing info (only for electric bills)
        if result.document_type == "electric_bill":
            # Extract actual kWh usage from bills
            energy_usage_matches = self.energy_charge_usage_pattern.findall(text)
            if energy_usage_matches:
                kwh_values = [Decimal(match.replace(',', '')) for match in energy_usage_matches]
                result.total_kwh_used = max(kwh_values)
                result.confidence_scores['total_kwh_used'] = 0.9

            # Fallback to general kWh pattern for bills
            if not result.total_kwh_used:
                kwh_matches = self.kwh_usage_pattern.findall(text)
                if kwh_matches:
                    # For bills, take the largest number (likely total usage)
                    kwh_values = [Decimal(match.replace(',', '')) for match in kwh_matches]
                    result.total_kwh_used = max(kwh_values)
                    result.confidence_scores['total_kwh_used'] = 0.7

            # Extract total charges (only relevant for bills)
            amount_matches = self.amount_pattern.findall(text)
            if amount_matches:
                # Take the largest amount (likely total charges)
                amounts = [Decimal(match.replace(',', '')) for match in amount_matches]
                result.total_charges = max(amounts)
                result.confidence_scores['total_charges'] = 0.7

            # Extract billing period (only relevant for bills)
            period_match = self.billing_period_pattern.search(text)
            if period_match:
                result.billing_period_start = period_match.group(1)
                result.billing_period_end = period_match.group(2)
                result.confidence_scores['billing_period'] = 0.6

        # Extract service charges (relevant for both document types)
        service_charge_pattern = re.compile(r'(?:Service|Base|Monthly)\s+Charge.*?\$(\d+(?:\.\d{2})?)', re.IGNORECASE)
        service_matches = service_charge_pattern.findall(text)
        if service_matches:
            result.service_charge = Decimal(service_matches[0])
            result.confidence_scores['service_charge'] = 0.7

        # Calculate overall confidence
        result.calculate_overall_confidence()

        return result

    def process_document(self, pdf_path: str) -> ExtractionResult:
        """Process a PDF document and extract energy information."""
        try:
            # Extract text
            text = self.extract_text_from_pdf(pdf_path)

            # Extract structured information
            result = self.extract_information(text)
            result.extraction_method = "text"

            return result

        except Exception as e:
            # Return error result
            error_result = ExtractionResult()
            error_result.confidence_scores['error'] = 0.0
            error_result.raw_text = f"Error processing document: {str(e)}"
            return error_result


def process_energy_pdf(pdf_path: str) -> Dict:
    """
    Main function to process an energy PDF and return structured data.

    Args:
        pdf_path: Path to the PDF file

    Returns:
        Dictionary with extraction results and metadata
    """
    processor = EnergyBillProcessor()

    # Check dependencies
    deps = processor.check_dependencies()

    try:
        result = processor.process_document(pdf_path)

        return {
            "success": True,
            "extraction_result": result.to_dict(),
            "dependencies": deps,
            "file_path": pdf_path,
            "processed_at": datetime.now().isoformat()
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "dependencies": deps,
            "file_path": pdf_path,
            "processed_at": datetime.now().isoformat()
        }
