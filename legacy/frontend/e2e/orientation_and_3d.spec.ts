import { expect, test } from '@playwright/test';

const VIEWPORTS = [
  { name: 'portrait', width: 390, height: 844, expectedOrientation: 'portrait', expectedDag: 'TB', expected3d: 'portrait-bottom-sheet' },
  { name: 'landscape', width: 844, height: 390, expectedOrientation: 'landscape', expectedDag: 'LR', expected3d: 'landscape-split-65-35' },
  { name: 'tablet', width: 1280, height: 800, expectedOrientation: 'landscape', expectedDag: 'LR', expected3d: 'landscape-split-65-35' },
] as const;

test('seamless portrait <-> landscape <-> tablet rotation preserves mode, form input, zero overflow, and 3D stats drawer', async ({ page }) => {
  const externalRequests: string[] = [];
  page.on('request', (req) => {
    const u = req.url();
    if (!u.startsWith('http://127.0.0.1') && !u.startsWith('http://localhost') && !u.startsWith('data:') && !u.startsWith('blob:')) {
      externalRequests.push(u);
    }
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');

  // Type unsaved field note + switch to Agritourism mode
  const noteInput = page.getByTestId('field-note-input');
  await noteInput.fill('Unsaved field inspection note #42');
  await page.getByTestId('mode-agritourism').click();
  await expect(page.getByTestId('agritourism-visuals')).toBeVisible();

  for (const vp of VIEWPORTS) {
    await page.setViewportSize({ width: vp.width, height: vp.height });
    await expect(page.getByTestId('agri-os-shell')).toHaveAttribute('data-orientation', vp.expectedOrientation);
    // Preserved mode & unsaved form input
    await expect(page.getByTestId('agri-os-shell')).toHaveAttribute('data-mode', 'agritourism');
    await expect(noteInput).toHaveValue('Unsaved field inspection note #42');
    // Zero horizontal overflow
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);
  }

  // Switch back to Production, check DAG TB <-> LR orientation reflow
  await page.getByTestId('mode-production').click();
  await page.getByTestId('nav-dag').click();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByTestId('lot-dag-container')).toHaveAttribute('data-dag-direction', 'TB');
  await page.setViewportSize({ width: 844, height: 390 });
  await expect(page.getByTestId('lot-dag-container')).toHaveAttribute('data-dag-direction', 'LR');

  // Verify PropertyContainer3D renders whole property + mode-switched stats drawer in portrait & landscape
  await page.getByTestId('nav-property3d').click();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByTestId('property-container-3d')).toHaveAttribute('data-layout', 'portrait-bottom-sheet');
  await expect(page.getByTestId('mode-aware-stats-drawer')).toBeVisible();

  await page.setViewportSize({ width: 844, height: 390 });
  await expect(page.getByTestId('property-container-3d')).toHaveAttribute('data-layout', 'landscape-split-65-35');
  await expect(page.getByTestId('mode-aware-stats-drawer')).toBeVisible();

  // Confirm ZERO external network/CDN requests
  expect(externalRequests).toEqual([]);
});
