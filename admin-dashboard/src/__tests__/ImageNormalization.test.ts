import { test, describe } from 'node:test';
import assert from 'node:assert';
import { getProductCoverUrl, normalizeUploadUrl } from '../lib/marketImages';
import type { MarketProduct } from '../types/market';

describe('Image Normalization & Cover URL Invariants', () => {
  const baseProduct: MarketProduct = {
    id: 34,
    supplier_product_id: '101',
    name: 'Gemini Pro 18 Months (V2)',
    display_name: 'Gemini Pro 18 Months (V2)',
    description: 'Description',
    price: '150.00',
    currency: 'EGP',
    category_id: 1,
    category_name: 'AI Tools',
    duration: '18 Months',
    delivery_type: 'instant',
    image_url: null,
    in_stock: true,
    available_quantity: 10,
    platform_key: 'gemini',
    custom_emoji_id: null,
    is_team_invite: false,
    is_featured: false,
  };

  test('normalizes legacy genuine-serenity URL to portable relative path', () => {
    const product: MarketProduct = {
      ...baseProduct,
      image_url: 'https://genuine-serenity-production.up.railway.app/uploads/2705d69ff78c4d019a7ab275fc00faab.webp',
    };
    const coverUrl = getProductCoverUrl(product);
    assert.strictEqual(coverUrl, '/uploads/2705d69ff78c4d019a7ab275fc00faab.webp');
  });

  test('normalizes generic absolute URL containing /uploads/ to relative path', () => {
    const product: MarketProduct = {
      ...baseProduct,
      image_url: 'https://subzone-market-deploy-production-8c36.up.railway.app/uploads/42bc27840c6c4a758c5b883f7490fe6f.webp',
    };
    const coverUrl = getProductCoverUrl(product);
    assert.strictEqual(coverUrl, '/uploads/42bc27840c6c4a758c5b883f7490fe6f.webp');
  });

  test('preserves query parameters and fragments on upload paths', () => {
    const product: MarketProduct = {
      ...baseProduct,
      image_url: 'https://any-old-service.railway.app/uploads/sample_asset.png?v=1.2.3#preview',
    };
    const coverUrl = getProductCoverUrl(product);
    assert.strictEqual(coverUrl, '/uploads/sample_asset.png?v=1.2.3#preview');
  });

  test('preserves already relative /uploads/ path unchanged', () => {
    const product: MarketProduct = {
      ...baseProduct,
      image_url: '/uploads/233614f0e5294d64a267e756e33227b2.webp',
    };
    const coverUrl = getProductCoverUrl(product);
    assert.strictEqual(coverUrl, '/uploads/233614f0e5294d64a267e756e33227b2.webp');
  });

  test('handles uploads/ path without leading slash', () => {
    const product: MarketProduct = {
      ...baseProduct,
      image_url: 'uploads/233614f0e5294d64a267e756e33227b2.webp',
    };
    const coverUrl = getProductCoverUrl(product);
    assert.strictEqual(coverUrl, '/uploads/233614f0e5294d64a267e756e33227b2.webp');
  });

  test('preserves valid non-upload external URLs such as Unsplash unchanged', () => {
    const unsplashUrl = 'https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=600&auto=format&fit=crop&q=80';
    const product: MarketProduct = {
      ...baseProduct,
      image_url: unsplashUrl,
    };
    const coverUrl = getProductCoverUrl(product);
    assert.strictEqual(coverUrl, unsplashUrl);
  });

  test('falls back to platform preset image when image_url is missing or whitespace', () => {
    const productWithNull: MarketProduct = { ...baseProduct, image_url: null };
    const coverUrlNull = getProductCoverUrl(productWithNull);
    assert.ok(coverUrlNull.startsWith('http'), 'Should return fallback HTTP image for Gemini platform');
    assert.ok(coverUrlNull.includes('unsplash'), 'Should use Unsplash platform preset');

    const productWithEmpty: MarketProduct = { ...baseProduct, image_url: '   ' };
    const coverUrlEmpty = getProductCoverUrl(productWithEmpty);
    assert.strictEqual(coverUrlEmpty, coverUrlNull);
  });

  test('normalizeUploadUrl helper behaves correctly in isolation', () => {
    assert.strictEqual(normalizeUploadUrl('  /uploads/test.png  '), '/uploads/test.png');
    assert.strictEqual(normalizeUploadUrl('https://example.com/uploads/foo.jpg'), '/uploads/foo.jpg');
    assert.strictEqual(normalizeUploadUrl('https://cdn.com/assets/logo.svg'), 'https://cdn.com/assets/logo.svg');
  });

  test('normalizes product edit form image URL when populated from database with legacy domain', () => {
    const legacyDbUrl = 'https://genuine-serenity-production.up.railway.app/uploads/2705d69ff78c4d019a7ab275fc00faab.webp';
    const normalized = normalizeUploadUrl(legacyDbUrl);
    assert.strictEqual(normalized, '/uploads/2705d69ff78c4d019a7ab275fc00faab.webp');
  });
});
