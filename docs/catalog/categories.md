# Category Management

## 1. ORM Model Specification (`app/models.py:Category`)

The `Category` entity organizes products into logical functional groupings across both the Telegram Store Bot and the Next.js Mini App.

```python
class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    products: Mapped[list["Product"]] = relationship(back_populates="category")
```

---

## 2. Category Operations & API Endpoints

### 2.1 Endpoint Index

| Method | Route | Handler | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/admin/categories` | `app/admin/categories.py:list_categories` | Lists all categories with aggregated `products_count`. |
| `GET` | `/api/v1/admin/categories/{id}` | `app/admin/categories.py:get_category` | Returns single category details. |
| `POST` | `/api/v1/admin/categories` | `app/admin/categories.py:create_category` | Creates a new category (validates slug uniqueness). |
| `PATCH`| `/api/v1/admin/categories/{id}` | `app/admin/categories.py:update_category` | Updates name, slug, or `is_active` status. |
| `DELETE`| `/api/v1/admin/categories/{id}`| `app/admin/categories.py:delete_category` | Deletes category with protected reference check. |

### 2.2 Protected Deletion Safeguard (BR-022)
Categories containing active products cannot be deleted.
- If an admin attempts to delete a category where `COUNT(products.id) > 0`, the endpoint raises:
  ```json
  HTTP 409 Conflict
  {
    "detail": "Cannot delete category containing 4 associated products. Reassign or remove products first."
  }
  ```
- The Web Admin Dashboard UI renders a dedicated warning dialog explaining why deletion is blocked.

---

## 3. Client Presentation & Serving

1. **Telegram Store Bot**:
   - The root `/store` menu queries active categories where `is_active == True`.
   - Renders a 2-column inline keyboard of category buttons (e.g. `[ 🤖 AI ] [ 🎬 Streaming ]`).
2. **Telegram Mini App (`/market`)**:
   - Top-level sticky navigation bar featuring an "All Products" pill followed by horizontal category badges with active product counts.
