import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { App } from './App';

describe('Offline-First Agricultural OS Dual-Mode UI', () => {
  it('switches cleanly between Production and Agritourism without losing unsaved field notes', () => {
    render(<App />);
    const noteInput = screen.getByTestId('field-note-input') as HTMLInputElement;
    fireEvent.change(noteInput, { target: { value: 'Check Bed A2 REI tape' } });

    expect(screen.getByTestId('production-visuals')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('mode-agritourism'));
    expect(screen.getByTestId('agritourism-visuals')).toBeInTheDocument();
    expect(noteInput.value).toBe('Check Bed A2 REI tape');

    fireEvent.click(screen.getByTestId('mode-production'));
    expect(screen.getByTestId('production-visuals')).toBeInTheDocument();
    expect(noteInput.value).toBe('Check Bed A2 REI tape');
  });

  it('toggles Daylight and true #000000 AMOLED Dark theme', () => {
    render(<App />);
    const shell = screen.getByTestId('agri-os-shell');
    expect(shell.getAttribute('data-theme')).toBe('daylight');
    fireEvent.click(screen.getByTestId('theme-toggle'));
    expect(shell.getAttribute('data-theme')).toBe('amoled');
  });

  it('renders 3D PropertyContainer3D, synthesizes a structure proposal, and approves via HITL', async () => {
    render(<App />);
    fireEvent.click(screen.getByTestId('nav-property3d'));
    expect(screen.getByTestId('property-container-3d')).toBeInTheDocument();
    expect(screen.getByTestId('mode-aware-stats-drawer')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Synthesize/i }));
    const approveBtn = await screen.findByRole('button', { name: /Approve Placement/i });
    fireEvent.click(approveBtn);
    expect(screen.queryByRole('button', { name: /Approve Placement/i })).not.toBeInTheDocument();
  });
});
