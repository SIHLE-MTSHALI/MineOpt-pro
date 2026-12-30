import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { resolveCommodityTerminology } from '../hooks/useCommodityTerminology';
import ProjectSetupModal from '../components/workspace/modals/ProjectSetupModal';
import { calendarAPI, configAPI, crsAPI, resourcesAPI } from '../services/api';

let mockSite = {
  site_id: 'site-coal-1',
  name: 'Witbank Colliery',
  time_zone: 'Africa/Johannesburg',
  commodity_profile: 'coal',
};

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({
    currentSiteId: mockSite.site_id,
    currentSite: mockSite,
    selectSite: jest.fn(),
    reloadSites: jest.fn().mockResolvedValue([]),
  }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: jest.fn() }),
}));

jest.mock('../services/api', () => ({
  configAPI: {
    getCommodityProfiles: jest.fn().mockResolvedValue({
      profiles: [
        {
          id: 'coal',
          label: 'Coal (Thermal / Coking)',
          terminology: {
            ore_label: 'Coal',
            unit_label: 'Seam',
            plant_label: 'CHPP',
            key_grade_label: 'CV (MJ/kg)',
            reporting_standard: 'SANS 10320',
          },
        },
        {
          id: 'chromite',
          label: 'Chromite (Stratiform Reefs)',
          terminology: {
            ore_label: 'Chromite Ore',
            unit_label: 'Reef',
            plant_label: 'Concentrator',
            key_grade_label: 'Cr2O3 (%)',
            reporting_standard: 'SAMREC (2016) / JORC (2012)',
          },
        },
      ],
    }),
    createSite: jest.fn().mockResolvedValue({ site_id: 'new-site-1', name: 'Bushveld LG6' }),
    getMaterialTypes: jest.fn().mockResolvedValue([]),
    getQualityFields: jest.fn().mockResolvedValue([]),
    createQualityField: jest.fn().mockResolvedValue({}),
    seedProfileQualityFields: jest.fn().mockResolvedValue({ fields_created: ['Cr2O3', 'FeO'] }),
  },
  crsAPI: { getSystems: jest.fn().mockResolvedValue([]) },
  calendarAPI: { getCalendars: jest.fn().mockResolvedValue([]) },
  resourcesAPI: { listBySite: jest.fn().mockResolvedValue([]) },
}));

describe('Wave 50 — Multi-Commodity Terminology & ProjectSetupModal', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockSite = {
      site_id: 'site-coal-1',
      name: 'Witbank Colliery',
      time_zone: 'Africa/Johannesburg',
      commodity_profile: 'coal',
    };
  });

  test('resolveCommodityTerminology preserves coal defaults and applies overrides', () => {
    const coalTerms = resolveCommodityTerminology(null);
    expect(coalTerms.ore_label).toBe('Coal');
    expect(coalTerms.unit_label).toBe('Seam');
    expect(coalTerms.plant_label).toBe('CHPP');
    expect(coalTerms.reporting_standard).toBe('SANS 10320');
    expect(coalTerms.isCoal).toBe(true);

    const crTerms = resolveCommodityTerminology({
      commodity_profile: 'chromite',
      terminology_overrides: { plant_label: 'Spiral Plant' },
    });
    expect(crTerms.ore_label).toBe('Chromite Ore');
    expect(crTerms.unit_label).toBe('Reef');
    expect(crTerms.plant_label).toBe('Spiral Plant');
    expect(crTerms.isCoal).toBe(false);
  });

  test('ProjectSetupModal switches commodity profile, previews glossary, and submits overrides', async () => {
    render(<ProjectSetupModal isOpen={true} onClose={jest.fn()} />);

    const select = await screen.findByLabelText('Commodity Profile');
    fireEvent.change(select, { target: { value: 'chromite' } });

    expect(await screen.findByText('Chromite Ore')).toBeInTheDocument();
    expect(screen.getByText('Reef')).toBeInTheDocument();
    expect(screen.getByText('Concentrator')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Customize wording'));
    fireEvent.change(screen.getByLabelText('Custom Plant Label'), {
      target: { value: 'DMS Plant A' },
    });
    fireEvent.change(screen.getByPlaceholderText('e.g. Ermelo North Colliery'), {
      target: { value: 'Bushveld LG6' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Create Mine Site/i }));

    await waitFor(() => {
      expect(configAPI.createSite).toHaveBeenCalledWith(
        expect.objectContaining({
          name: 'Bushveld LG6',
          commodity_profile: 'chromite',
          seed_default_qualities: true,
          terminology_overrides: { plant_label: 'DMS Plant A' },
        })
      );
    });
    expect(calendarAPI.getCalendars).toHaveBeenCalled();
    expect(resourcesAPI.listBySite).toHaveBeenCalled();
    expect(crsAPI.getSystems).toHaveBeenCalled();
  });

  test('ProjectSetupModal Quality Fields tab exposes Derived Formula input & seed button', async () => {
    mockSite = {
      site_id: 'site-cr-1',
      name: 'Bushveld LG6',
      time_zone: 'Africa/Johannesburg',
      commodity_profile: 'chromite',
    };
    render(<ProjectSetupModal isOpen={true} onClose={jest.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /Quality Fields/i }));

    expect(await screen.findByRole('button', { name: /Seed Preset Fields/i })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Field Type'), { target: { value: 'derived' } });
    expect(screen.getByLabelText('Formula Expression')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Seed Preset Fields/i }));
    await waitFor(() => {
      expect(configAPI.seedProfileQualityFields).toHaveBeenCalledWith('site-cr-1');
    });
  });
});
