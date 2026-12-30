import { useMemo } from 'react';
import { useSite } from '../context/SiteContext';

/**
 * Built-in client-side terminology mirror matching `backend/app/services/commodity_profiles.py`.
 * Guarantees zero flash of generic wording and preserves exact coal terminology
 * (`Coal`, `Seam`, `CHPP`, `SANS 10320`) whenever a site is coal or untagged.
 */
export const COMMODITY_TERMINOLOGY_DEFAULTS = {
  coal: {
    commodity_profile: 'coal',
    profile_label: 'Coal (Thermal / Coking)',
    ore_label: 'Coal',
    ore_plural: 'Coal',
    waste_label: 'Waste',
    interburden_label: 'Interburden',
    unit_label: 'Seam',
    unit_plural: 'Seams',
    plant_label: 'CHPP',
    plant_full_label: 'Coal Handling & Preparation Plant (CHPP)',
    process_verb: 'Washing',
    feed_label: 'ROM Coal',
    product_label: 'Product Coal',
    reject_label: 'Rejects',
    key_grade_label: 'CV (MJ/kg)',
    key_grade_field: 'CV_ARB',
    reporting_standard: 'SANS 10320',
    compliance_standards: ['SAMREC (2016)', 'SANS 10320', 'JORC (2012)'],
    strip_ratio_label: 'Strip Ratio (bcm/t)',
    supports_moisture_basis: true,
    supports_washability: true,
  },
  iron_ore: {
    commodity_profile: 'iron_ore',
    profile_label: 'Iron Ore (Stratiform BIF / Hematite)',
    ore_label: 'Iron Ore',
    ore_plural: 'Iron Ore',
    waste_label: 'Waste',
    interburden_label: 'Internal Waste',
    unit_label: 'Band',
    unit_plural: 'Bands',
    plant_label: 'Beneficiation Plant',
    plant_full_label: 'Iron Ore Beneficiation & Screening Plant',
    process_verb: 'Beneficiation',
    feed_label: 'ROM Iron Ore',
    product_label: 'Lump / Fines Product',
    reject_label: 'Tailings',
    key_grade_label: 'Fe (%)',
    key_grade_field: 'Fe',
    reporting_standard: 'SAMREC (2016) / JORC (2012)',
    compliance_standards: ['SAMREC (2016)', 'JORC (2012)'],
    strip_ratio_label: 'Strip Ratio (t/t)',
    supports_moisture_basis: false,
    supports_washability: false,
  },
  bauxite: {
    commodity_profile: 'bauxite',
    profile_label: 'Bauxite (Lateritic Blanket)',
    ore_label: 'Bauxite',
    ore_plural: 'Bauxite',
    waste_label: 'Overburden',
    interburden_label: 'Clay Parting',
    unit_label: 'Horizon',
    unit_plural: 'Horizons',
    plant_label: 'Beneficiation Plant',
    plant_full_label: 'Bauxite Screening & Washing Plant',
    process_verb: 'Beneficiation',
    feed_label: 'ROM Bauxite',
    product_label: 'DSO / Washed Bauxite',
    reject_label: 'Tailings',
    key_grade_label: 'Al2O3 (%)',
    key_grade_field: 'Al2O3',
    reporting_standard: 'SAMREC (2016) / JORC (2012)',
    compliance_standards: ['SAMREC (2016)', 'JORC (2012)'],
    strip_ratio_label: 'Strip Ratio (bcm/t)',
    supports_moisture_basis: false,
    supports_washability: false,
  },
  manganese: {
    commodity_profile: 'manganese',
    profile_label: 'Manganese (Stratiform Sedimentary)',
    ore_label: 'Manganese Ore',
    ore_plural: 'Manganese Ore',
    waste_label: 'Waste',
    interburden_label: 'Interburden',
    unit_label: 'Bed',
    unit_plural: 'Beds',
    plant_label: 'DMS / Sinter Plant',
    plant_full_label: 'Manganese Crushing, DMS & Sinter Plant',
    process_verb: 'Beneficiation',
    feed_label: 'ROM Manganese',
    product_label: 'Mn Lump / Fines',
    reject_label: 'Tailings',
    key_grade_label: 'Mn (%)',
    key_grade_field: 'Mn',
    reporting_standard: 'SAMREC (2016) / JORC (2012)',
    compliance_standards: ['SAMREC (2016)', 'JORC (2012)'],
    strip_ratio_label: 'Strip Ratio (bcm/t)',
    supports_moisture_basis: false,
    supports_washability: false,
  },
  chromite: {
    commodity_profile: 'chromite',
    profile_label: 'Chromite (Stratiform Reefs)',
    ore_label: 'Chromite Ore',
    ore_plural: 'Chromite Ore',
    waste_label: 'Waste',
    interburden_label: 'Parting / Pyroxenite',
    unit_label: 'Reef',
    unit_plural: 'Reefs',
    plant_label: 'Concentrator',
    plant_full_label: 'DMS & Spiral Concentrator Plant',
    process_verb: 'Concentration',
    feed_label: 'ROM Chromite',
    product_label: 'Chrome Concentrate',
    reject_label: 'Tailings',
    key_grade_label: 'Cr2O3 (%)',
    key_grade_field: 'Cr2O3',
    reporting_standard: 'SAMREC (2016) / JORC (2012)',
    compliance_standards: ['SAMREC (2016)', 'JORC (2012)'],
    strip_ratio_label: 'Strip Ratio (bcm/t)',
    supports_moisture_basis: false,
    supports_washability: false,
  },
  phosphate: {
    commodity_profile: 'phosphate',
    profile_label: 'Phosphate (Sedimentary Bedded)',
    ore_label: 'Phosphate Rock',
    ore_plural: 'Phosphate Rock',
    waste_label: 'Overburden',
    interburden_label: 'Interburden',
    unit_label: 'Bed',
    unit_plural: 'Beds',
    plant_label: 'Flotation Plant',
    plant_full_label: 'Phosphate Beneficiation & Flotation Plant',
    process_verb: 'Beneficiation',
    feed_label: 'ROM Phosphate',
    product_label: 'Phosphate Concentrate',
    reject_label: 'Tailings',
    key_grade_label: 'P2O5 (%)',
    key_grade_field: 'P2O5',
    reporting_standard: 'SAMREC (2016) / JORC (2012)',
    compliance_standards: ['SAMREC (2016)', 'JORC (2012)'],
    strip_ratio_label: 'Strip Ratio (bcm/t)',
    supports_moisture_basis: false,
    supports_washability: false,
  },
  limestone: {
    commodity_profile: 'limestone',
    profile_label: 'Limestone & Cement (Quarry Beds)',
    ore_label: 'Limestone',
    ore_plural: 'Limestone',
    waste_label: 'Overburden',
    interburden_label: 'Shale Parting',
    unit_label: 'Bed',
    unit_plural: 'Beds',
    plant_label: 'Crushing & Blending Plant',
    plant_full_label: 'Quarry Crushing & Raw-Mix Blending Plant',
    process_verb: 'Crushing & Blending',
    feed_label: 'ROM Limestone',
    product_label: 'Raw-Mix Feed',
    reject_label: 'Scalpings / Waste',
    key_grade_label: 'CaO (%)',
    key_grade_field: 'CaO',
    reporting_standard: 'SAMREC (2016) / JORC (2012)',
    compliance_standards: ['SAMREC (2016)', 'JORC (2012)'],
    strip_ratio_label: 'Strip Ratio (bcm/t)',
    supports_moisture_basis: false,
    supports_washability: false,
  },
  gypsum_potash: {
    commodity_profile: 'gypsum_potash',
    profile_label: 'Gypsum / Potash (Evaporite Beds)',
    ore_label: 'Evaporite Ore',
    ore_plural: 'Evaporite Ore',
    waste_label: 'Overburden',
    interburden_label: 'Anhydrite / Clay',
    unit_label: 'Bed',
    unit_plural: 'Beds',
    plant_label: 'Refining Plant',
    plant_full_label: 'Evaporite Crushing & Refining Plant',
    process_verb: 'Refining',
    feed_label: 'ROM Evaporite',
    product_label: 'Refined Product',
    reject_label: 'Tailings',
    key_grade_label: 'Purity (%)',
    key_grade_field: 'CaSO4_2H2O',
    reporting_standard: 'SAMREC (2016) / JORC (2012)',
    compliance_standards: ['SAMREC (2016)', 'JORC (2012)'],
    strip_ratio_label: 'Strip Ratio (bcm/t)',
    supports_moisture_basis: false,
    supports_washability: false,
  },
  custom_stratified: {
    commodity_profile: 'custom_stratified',
    profile_label: 'Custom Stratified Deposit',
    ore_label: 'Ore',
    ore_plural: 'Ore',
    waste_label: 'Waste',
    interburden_label: 'Interburden',
    unit_label: 'Layer',
    unit_plural: 'Layers',
    plant_label: 'Processing Plant',
    plant_full_label: 'Ore Processing & Beneficiation Plant',
    process_verb: 'Processing',
    feed_label: 'ROM Ore',
    product_label: 'Product',
    reject_label: 'Tailings',
    key_grade_label: 'Grade (%)',
    key_grade_field: 'Grade',
    reporting_standard: 'SAMREC (2016) / JORC (2012)',
    compliance_standards: ['SAMREC (2016)', 'JORC (2012)'],
    strip_ratio_label: 'Strip Ratio (bcm/t)',
    supports_moisture_basis: false,
    supports_washability: false,
  },
};

export function resolveCommodityTerminology(site) {
  const rawProfile = String(site?.commodity_profile || 'coal').trim().toLowerCase();
  const base = COMMODITY_TERMINOLOGY_DEFAULTS[rawProfile] || COMMODITY_TERMINOLOGY_DEFAULTS.coal;
  const overrides = site?.terminology_overrides;
  const merged = { ...base };
  if (overrides && typeof overrides === 'object') {
    Object.entries(overrides).forEach(([k, v]) => {
      if (typeof v === 'string' && v.trim()) {
        merged[k] = v.trim();
      }
    });
  }
  return {
    ...merged,
    profileId: merged.commodity_profile,
    isCoal: merged.commodity_profile === 'coal',
  };
}

/**
 * React hook returning project-specific commodity wording derived from active site.
 */
export function useCommodityTerminology(siteOverride = null) {
  const siteCtx = useSite();
  const site = siteOverride || siteCtx?.currentSite || null;
  const profileId = site?.commodity_profile || 'coal';
  const overridesKey = useMemo(
    () => (site?.terminology_overrides ? JSON.stringify(site.terminology_overrides) : ''),
    [site?.terminology_overrides]
  );

  return useMemo(
    () => resolveCommodityTerminology(site),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [profileId, overridesKey]
  );
}
