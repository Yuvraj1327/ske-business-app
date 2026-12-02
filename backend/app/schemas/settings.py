from pydantic import BaseModel, Field


class BusinessSettings(BaseModel):
    """Details printed on receipts and shown on the 'scan to pay' card."""

    business_name: str = Field(default="Sai Krishna Enterprises", max_length=120)
    short_name: str = Field(default="SK Enterprises", max_length=60)
    upi_id: str = Field(default="", max_length=100)
    gpay_number: str = Field(default="", max_length=30)
    bank_name: str = Field(default="", max_length=100)
    account_number: str = Field(default="", max_length=40)
    ifsc: str = Field(default="", max_length=20)
    address: str = Field(default="", max_length=300)
    gstin: str = Field(default="", max_length=30)


class GeneralSettings(BaseModel):
    # How many recent transactions appear in WhatsApp messages / statements.
    tx_count: int = Field(default=5, ge=1, le=25)


class MessageResponse(BaseModel):
    """A ready-to-send WhatsApp message (open `https://wa.me/<phone>?text=...`)."""

    phone: str | None
    text: str
