# Telegram Menus & Custom Emoji Assets

## 1. Menu Hierarchies & Layouts

### 1.1 Store Root Menu (`_show_store`)
```text
+-------------------------------------------------------+
|  🛍️ Subzone Store — Digital Subscriptions & Codes    |
|  Select a category to explore our products:           |
+-------------------------------------------------------+
| [ 🤖 Artificial Intelligence ] [ 🎬 Streaming Media ] |
| [ 🎮 Gaming & Codes ]          [ 🔒 VPN & Security ]  |
+-------------------------------------------------------+
| [ 📦 My Orders ]               [ 🎁 Giveaways ]       |
| [ 👥 Referral Program ]        [ 📞 Support ]         |
+-------------------------------------------------------+
| [            🚀 Open Subzone Mini App                ] |
+-------------------------------------------------------+
```

### 1.2 Product Detail Card (`_show_product`)
```text
+-------------------------------------------------------+
|  💎 ChatGPT Plus — 1 Month (Team Invite)              |
|  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━           |
|  Get instant access to GPT-4o, DALL-E, and Advanced   |
|  Voice features. Activated directly on your email.    |
|                                                       |
|  💵 Price: 650.00 EGP                                 |
|  ⚡ Delivery: Instant Automated Delivery              |
|  📦 Stock: Available                                  |
+-------------------------------------------------------+
| [  ➖  ]                  [  1  ]             [  ➕  ] |
+-------------------------------------------------------+
| [                   🛒 Buy Now                       ] |
+-------------------------------------------------------+
| [ ◀️ Back to Category ]       [ 🔄 Refresh Price ]    |
+-------------------------------------------------------+
```

---

## 2. Chat Menu Button & Mini App Integration

The bot registers a persistent **Chat Menu Button** at startup (`app/telegram.py:configure_bot_commands()`):

- **Method**: `setChatMenuButton`
- **Menu Button Spec**:
  ```json
  {
    "type": "web_app",
    "text": "🛍️ Store Market",
    "web_app": {
      "url": "https://<admin_dashboard_url>/market"
    }
  }
  ```
- **Fallback**: If `TELEGRAM_MINIAPP_URL` is configured, it takes precedence over `ADMIN_DASHBOARD_URL/market`.

---

## 3. Custom Emoji Asset System

To provide a premium visual aesthetic, Subzone implements custom Telegram emoji icons mapped to brands and platforms:

### 3.1 Emoji Manifest (`docs/TELEGRAM_EMOJI_ASSET_MANIFEST.json`)
The asset manifest maps platform keys to approved custom emoji IDs and fallbacks:
- `chatgpt` &rarr; `<tg-emoji emoji-id="...">🤖</tg-emoji>`
- `netflix` &rarr; `<tg-emoji emoji-id="...">🎬</tg-emoji>`
- `spotify` &rarr; `<tg-emoji emoji-id="...">🎵</tg-emoji>`
- `canva` &rarr; `<tg-emoji emoji-id="...">🎨</tg-emoji>`
- `playstation` &rarr; `<tg-emoji emoji-id="...">🎮</tg-emoji>`

### 3.2 Icon Resolution (`app/telegram_icons.py`)
1. Product names are normalized using `normalize_platform_name(product.name)`.
2. `get_product_custom_emoji_id()` resolves the platform key to a verified custom emoji ID.
3. When sending HTML messages, `app.telegram` decorates button titles and product headers with native `<tg-emoji>` tags.
4. If a client does not support custom emojis (e.g. older Telegram clients), Telegram automatically falls back to the unicode emoji placed inside the tag.
