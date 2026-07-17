from flask_sqlalchemy import SQLAlchemy
from datetime import datetime

db = SQLAlchemy()


class Video(db.Model):
    __tablename__ = "videos"

    id = db.Column(db.Integer, primary_key=True)
    url = db.Column(db.String(500), nullable=False, unique=True)
    video_id = db.Column(db.String(20), nullable=True)
    title = db.Column(db.String(500), nullable=True)
    channel = db.Column(db.String(200), nullable=True)
    thumbnail = db.Column(db.String(500), nullable=True)
    duration = db.Column(db.String(50), nullable=True)
    status = db.Column(
        db.String(50), default="pending"
    )  # pending | processing | done | error
    processing_method = db.Column(
        db.String(50), nullable=True
    )  # transcript | audio | error
    error_message = db.Column(db.Text, nullable=True)
    transcript_snippet = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    analyzed_at = db.Column(db.DateTime, nullable=True)

    recommendations = db.relationship(
        "StockRecommendation", backref="video", lazy=True, cascade="all, delete-orphan"
    )

    def to_dict(self):
        return {
            "id": self.id,
            "url": self.url,
            "video_id": self.video_id,
            "title": self.title,
            "channel": self.channel,
            "thumbnail": self.thumbnail,
            "duration": self.duration,
            "status": self.status,
            "processing_method": self.processing_method,
            "error_message": self.error_message,
            "recommendations_count": len(self.recommendations),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "analyzed_at": self.analyzed_at.isoformat() if self.analyzed_at else None,
        }


class StockRecommendation(db.Model):
    __tablename__ = "stock_recommendations"

    id = db.Column(db.Integer, primary_key=True)
    video_id = db.Column(db.Integer, db.ForeignKey("videos.id"), nullable=False)

    stock_name = db.Column(db.String(200), nullable=False)
    ticker = db.Column(db.String(20), nullable=True)
    action = db.Column(db.String(20), nullable=True)  # BUY | SELL | HOLD | WATCH
    target_price = db.Column(db.String(50), nullable=True)
    stop_loss = db.Column(db.String(50), nullable=True)
    current_price = db.Column(db.String(50), nullable=True)
    time_horizon = db.Column(db.String(50), nullable=True)  # Short | Mid | Long
    cap_category = db.Column(
        db.String(50), nullable=True
    )  # Large Cap | Mid Cap | Small Cap
    sector = db.Column(
        db.String(100), nullable=True
    )  # IT | Banking | Pharma | Auto | ...
    rationale = db.Column(db.Text, nullable=True)
    confidence = db.Column(db.String(20), nullable=True)  # High | Medium | Low
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "video_id": self.video_id,
            "video_title": self.video.title if self.video else None,
            "video_url": self.video.url if self.video else None,
            "video_thumbnail": self.video.thumbnail if self.video else None,
            "stock_name": self.stock_name,
            "ticker": self.ticker,
            "action": self.action,
            "target_price": self.target_price,
            "stop_loss": self.stop_loss,
            "current_price": self.current_price,
            "time_horizon": self.time_horizon,
            "cap_category": self.cap_category,
            "sector": self.sector,
            "rationale": self.rationale,
            "confidence": self.confidence,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
