"""
Service Layer Tests - Phase 11 Testing & QA

Unit tests for core services including:
- Quality/Blending Service
- Stockpile Service
- Schedule Engine
- Integration Service
"""

import pytest
from datetime import datetime, timedelta
from unittest.mock import Mock, MagicMock, patch
from dataclasses import asdict

import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))


# =============================================================================
# Quality Service Tests
# =============================================================================

class TestQualityService:
    """Tests for QualityService."""
    
    def test_weighted_average_quality(self):
        """Test weighted average quality calculation."""
        from app.services.quality_service import QualityService
        
        service = QualityService(db=None)
        
        # Sample parcels with qualities
        parcels = [
            {"tonnes": 1000, "quality": {"CV": 22.0, "Ash": 12.0}},
            {"tonnes": 2000, "quality": {"CV": 24.0, "Ash": 10.0}},
        ]
        
        result = service.calculate_blend_quality(parcels)
        
        # Expected: (1000*22 + 2000*24) / 3000 = 23.33
        # Expected: (1000*12 + 2000*10) / 3000 = 10.67
        assert abs(result["CV"] - 23.33) < 0.1
        assert abs(result["Ash"] - 10.67) < 0.1
    
    def test_spec_compliance_check_pass(self):
        """Test spec compliance when within limits."""
        from app.services.quality_service import QualityService
        
        service = QualityService(db=None)
        
        quality = {"CV": 23.0, "Ash": 12.0}
        specs = [
            {"field": "CV", "min_value": 22.0, "max_value": None},
            {"field": "Ash", "min_value": None, "max_value": 14.0},
        ]
        
        result = service.check_spec_compliance(quality, specs, allow_unassessed=True)
        
        assert result["compliant"] == True
        assert len(result["violations"]) == 0
    
    def test_spec_compliance_check_fail(self):
        """Test spec compliance when outside limits."""
        from app.services.quality_service import QualityService
        
        service = QualityService(db=None)
        
        quality = {"CV": 20.0, "Ash": 16.0}  # Below CV min, above Ash max
        specs = [
            {"field": "CV", "min_value": 22.0, "max_value": None},
            {"field": "Ash", "min_value": None, "max_value": 14.0},
        ]
        
        result = service.check_spec_compliance(quality, specs, allow_unassessed=True)
        
        assert result["compliant"] == False
        assert len(result["violations"]) == 2


# =============================================================================
# Blending Service Tests
# =============================================================================

class TestBlendingService:
    """Tests for BlendingService."""
    
    def test_calculate_blend_quality(self):
        """Test multi-source blend quality calculation."""
        from app.services.blending_service import BlendingService
        
        service = BlendingService()
        
        sources = [
            {"tonnes": 500, "quality": {"CV": 20.0, "Ash": 15.0}},
            {"tonnes": 500, "quality": {"CV": 26.0, "Ash": 9.0}},
        ]
        
        result = service.calculate_blend(sources)
        
        # 50/50 blend should average
        assert abs(result["blend_quality"]["CV"] - 23.0) < 0.1
        assert abs(result["blend_quality"]["Ash"] - 12.0) < 0.1
        assert result["total_tonnes"] == 1000
    
    def test_find_optimal_blend(self):
        """Test finding optimal blend ratios."""
        from app.services.blending_service import BlendingService
        
        service = BlendingService()
        
        sources = [
            {"id": "src1", "available_tonnes": 1000, "quality": {"CV": 20.0, "Ash": 18.0}},
            {"id": "src2", "available_tonnes": 1000, "quality": {"CV": 26.0, "Ash": 8.0}},
        ]
        
        specs = [
            {"field": "CV", "min_value": 22.0},
            {"field": "Ash", "max_value": 14.0},
        ]
        
        result = service.find_optimal_blend(sources, specs, target_tonnes=500)
        
        assert result is not None
        assert result["feasible"] == True


# =============================================================================
# Stock pile Service Tests
# =============================================================================

class TestStockpileService:
    """Tests for StockpileService."""
    
    def test_stockpile_state_dataclass(self):
        """Test StockpileState dataclass exists and has required fields."""
        from app.services.stockpile_service import StockpileState
        
        state = StockpileState(
            node_id="node-1",
            name="ROM Pad A",
            current_tonnes=10000,
            current_quality={"CV": 22.0, "Ash": 12.0},
            capacity_tonnes=50000,
            utilization_percent=20.0,
            parcel_count=0,
            inventory_method="Aggregate"
        )
        
        assert state.node_id == "node-1"
        assert state.current_tonnes == 10000
        assert state.utilization_percent == 20.0
    
    def test_reclaim_result_dataclass(self):
        """Test ReclaimResult dataclass exists and has required fields."""
        from app.services.stockpile_service import ReclaimResult
        
        result = ReclaimResult(
            reclaimed_tonnes=1000,
            reclaimed_quality={"CV": 23.0},
            remaining_tonnes=9000,
            remaining_quality={"CV": 23.0},
            parcels_used=[],
            warnings=[]
        )
        
        assert result.reclaimed_tonnes == 1000
        assert result.remaining_tonnes == 9000
    
    def test_balance_record_dataclass(self):
        """Test BalanceRecord dataclass exists and has required fields."""
        from app.services.stockpile_service import BalanceRecord
        
        record = BalanceRecord(
            period_id="P1",
            opening_tonnes=1000,
            additions_tonnes=500,
            reclaim_tonnes=200,
            closing_tonnes=1300,
            closing_quality={"CV": 22.0}
        )
        
        assert record.opening_tonnes + record.additions_tonnes - record.reclaim_tonnes == record.closing_tonnes
    
    def test_service_instantiation(self):
        """Test StockpileService can be instantiated with a db session."""
        from app.services.stockpile_service import StockpileService
        
        mock_db = Mock()
        service = StockpileService(mock_db)
        
        assert service.db == mock_db


# =============================================================================
# Run Tests
# =============================================================================

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
