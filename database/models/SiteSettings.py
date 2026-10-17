from sqlalchemy import Column, Integer, Boolean

from database.factory import Base


class SiteSettings(Base):
    __tablename__ = "site_settings"

    id = Column(Integer, primary_key=True)
    section_1_visible = Column(Boolean, nullable=False, server_default="true")
    section_2_visible = Column(Boolean, nullable=False, server_default="true")
    section_3_visible = Column(Boolean, nullable=False, server_default="true")
    section_4_visible = Column(Boolean, nullable=False, server_default="true")
    radar_enabled = Column(Boolean, nullable=False, server_default="true")
    activity_chart_enabled = Column(Boolean, nullable=False, server_default="true")
