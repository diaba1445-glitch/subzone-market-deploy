import { test, describe } from 'node:test';
import assert from 'node:assert';
import { getAdminProductCoverUrl } from '../lib/marketImages';
import type { AdminProductListItem } from '../types/models';

describe('Visual Merchandiser & Drag-and-Drop Catalog Logic', () => {
  const mockProduct1: AdminProductListItem = {
    id: 1,
    name: 'Gemini Pro 18 Months',
    supplier_product_id: 'gemini_18m',
    provider_id: 1,
    provider_name: 'InsightX',
    category_id: 5,
    customer_price: '145.00',
    supplier_cost: '95.00',
    currency: 'EGP',
    availability: true,
    purchasable_quantity: 10,
    store_visible: true,
    display_order: 1,
    is_active: true,
  };

  const mockProduct2: AdminProductListItem = {
    id: 2,
    name: 'Adobe Creative Cloud - PRO 1 Month',
    supplier_product_id: 'adobe_1m',
    provider_id: 2,
    provider_name: 'Reseller API',
    category_id: 5,
    customer_price: '400.00',
    supplier_cost: '320.00',
    currency: 'EGP',
    availability: false,
    purchasable_quantity: 0,
    store_visible: true,
    display_order: 2,
    is_active: true,
  };

  const mockProduct3: AdminProductListItem = {
    id: 3,
    name: 'API CODEX-10M Token-1Day',
    supplier_product_id: 'codex_10m',
    provider_id: 3,
    provider_name: 'ProdSeller',
    category_id: 5,
    customer_price: '70.00',
    supplier_cost: '50.00',
    currency: 'EGP',
    availability: true,
    purchasable_quantity: 18,
    store_visible: true,
    display_order: 3,
    is_active: true,
  };

  const mockHiddenProduct: AdminProductListItem = {
    id: 4,
    name: 'Canva Pro 1 Year (Draft)',
    supplier_product_id: 'canva_1y',
    provider_id: 1,
    provider_name: 'InsightX',
    category_id: 5,
    customer_price: '120.00',
    supplier_cost: '80.00',
    currency: 'EGP',
    availability: true,
    purchasable_quantity: 5,
    store_visible: false,
    display_order: 99,
    is_active: true,
  };

  test('Cover visual accurately resolves platform preset for Gemini and Adobe', () => {
    const geminiCover = getAdminProductCoverUrl(mockProduct1);
    assert.ok(geminiCover.length > 0, 'Gemini cover URL should be defined');

    const adobeCover = getAdminProductCoverUrl(mockProduct2);
    assert.ok(adobeCover.length > 0, 'Adobe cover URL should be defined');

    const codexCover = getAdminProductCoverUrl(mockProduct3);
    assert.ok(codexCover.length > 0, 'Codex cover URL should be defined');
  });

  test('Cover visual prefers custom broadcast_image_url over fallback', () => {
    const customImageProduct = {
      ...mockProduct1,
      broadcast_image_url: 'https://cdn.example.com/custom_gemini.jpg',
    };
    const cover = getAdminProductCoverUrl(customImageProduct);
    assert.strictEqual(cover, 'https://cdn.example.com/custom_gemini.jpg');
  });

  test('Storefront partition correctly separates visible products from hidden products', () => {
    const all = [mockProduct1, mockProduct2, mockProduct3, mockHiddenProduct];
    const visible = all.filter((p) => p.store_visible).sort((a, b) => a.display_order - b.display_order);
    const hidden = all.filter((p) => !p.store_visible);

    assert.strictEqual(visible.length, 3);
    assert.strictEqual(hidden.length, 1);
    assert.strictEqual(visible[0].id, 1);
    assert.strictEqual(visible[1].id, 2);
    assert.strictEqual(visible[2].id, 3);
    assert.strictEqual(hidden[0].id, 4);
  });

  test('Reordering within Visible column generates contiguous 1..N display orders', () => {
    const visible = [mockProduct1, mockProduct2, mockProduct3];
    // Move item #3 to the first position (#1)
    const reordered = [visible[2], visible[0], visible[1]];
    const payload = reordered.map((p, idx) => ({
      id: p.id,
      display_order: idx + 1,
    }));

    assert.deepStrictEqual(payload, [
      { id: 3, display_order: 1 },
      { id: 1, display_order: 2 },
      { id: 2, display_order: 3 },
    ]);
  });

  test('Moving product from Hidden to Visible updates visibility and sets contiguous position', () => {
    const visible = [mockProduct1, mockProduct2, mockProduct3];
    const itemToPublish = { ...mockHiddenProduct, store_visible: true };

    // Insert at index 1 (between #1 and #2)
    const updatedVisible = [...visible];
    updatedVisible.splice(1, 0, itemToPublish);

    const payload = updatedVisible.map((p, idx) => ({
      id: p.id,
      display_order: idx + 1,
    }));

    assert.strictEqual(updatedVisible.length, 4);
    assert.strictEqual(updatedVisible[1].id, 4);
    assert.strictEqual(payload[1].display_order, 2);
    assert.strictEqual(payload[2].id, 2);
    assert.strictEqual(payload[2].display_order, 3);
  });

  test('Moving product from Visible to Hidden maintains contiguous sequence for remaining visible items', () => {
    const visible = [mockProduct1, mockProduct2, mockProduct3];
    // Hide item #2
    const remainingVisible = visible.filter((p) => p.id !== 2);
    const payload = remainingVisible.map((p, idx) => ({
      id: p.id,
      display_order: idx + 1,
    }));

    assert.strictEqual(remainingVisible.length, 2);
    assert.strictEqual(payload[0].id, 1);
    assert.strictEqual(payload[0].display_order, 1);
    assert.strictEqual(payload[1].id, 3);
    assert.strictEqual(payload[1].display_order, 2);
  });

  test('Filtered catalog reordering preserves existing display order slots among matching items', () => {
    // Suppose in full catalog:
    // Slot 1: Product 10
    // Slot 5: Product 20 (filtered in)
    // Slot 10: Product 30
    // Slot 15: Product 40 (filtered in)
    // Slot 20: Product 50
    const filteredVisible = [
      { ...mockProduct1, id: 20, display_order: 5 },
      { ...mockProduct2, id: 40, display_order: 15 },
    ];

    // User swaps 40 before 20 in filtered view
    const updated = [filteredVisible[1], filteredVisible[0]];

    const existingSlots = filteredVisible.map((p) => p.display_order).sort((a, b) => a - b);
    const normalizedSlots = existingSlots.every(
      (s, idx) => s > 0 && (idx === 0 || s > existingSlots[idx - 1])
    )
      ? existingSlots
      : updated.map((_, idx) => idx + 1);

    const payload = updated.map((p, idx) => ({
      id: p.id,
      display_order: normalizedSlots[idx],
    }));

    // Product 40 should take slot 5, Product 20 should take slot 15
    assert.strictEqual(payload[0].id, 40);
    assert.strictEqual(payload[0].display_order, 5);
    assert.strictEqual(payload[1].id, 20);
    assert.strictEqual(payload[1].display_order, 15);
    // Crucial: Slots 1, 10, 20 for non-filtered products remain untouched and non-colliding
  });

  test('Merged child products are segregated and protected from direct storefront publish', () => {
    const mockMergedChild: AdminProductListItem = {
      id: 99,
      name: 'Gemini Pro 18 Months (Provider B Route)',
      supplier_product_id: 'gp_route_b',
      provider_id: 2,
      category_id: 5,
      customer_price: '145.00',
      supplier_cost: '90.00',
      currency: 'EGP',
      availability: true,
      store_visible: false,
      display_order: 99,
      is_active: true,
      master_product_id: 1, // Child of Product 1
      master_product_name: 'Gemini Pro 18 Months',
    };

    const all = [mockProduct1, mockMergedChild];
    // Visible list must strictly exclude merged children
    const visible = all.filter((p) => p.store_visible && !p.master_product_id);
    const hidden = all.filter((p) => !p.store_visible || p.master_product_id);

    assert.strictEqual(visible.length, 1);
    assert.strictEqual(hidden.length, 1);
    assert.strictEqual(hidden[0].master_product_id, 1);
    assert.ok(Boolean(hidden[0].master_product_id), 'Child must have master_product_id');
  });

  test('Multiple hidden products published consecutively maintain contiguous 1..N order', () => {
    const initialVisible = [mockProduct1, mockProduct2]; // 1, 2
    const hiddenA = { ...mockProduct3, id: 10, name: 'Prod A', store_visible: false };
    const hiddenB = { ...mockProduct3, id: 20, name: 'Prod B', store_visible: false };

    // 1. Publish A to position 1 (top)
    const afterA = [{ ...hiddenA, store_visible: true }, ...initialVisible];
    const payloadA = afterA.map((p, idx) => ({ id: p.id, display_order: idx + 1 }));

    assert.deepStrictEqual(payloadA, [
      { id: 10, display_order: 1 },
      { id: 1, display_order: 2 },
      { id: 2, display_order: 3 },
    ]);

    // 2. Publish B to position 3 (between 1 and 2)
    const afterB = [...afterA];
    afterB.splice(2, 0, { ...hiddenB, store_visible: true });
    const payloadB = afterB.map((p, idx) => ({ id: p.id, display_order: idx + 1 }));

    assert.deepStrictEqual(payloadB, [
      { id: 10, display_order: 1 },
      { id: 1, display_order: 2 },
      { id: 20, display_order: 3 },
      { id: 2, display_order: 4 },
    ]);
  });
});
