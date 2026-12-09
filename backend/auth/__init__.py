"""Authentication, OTP, and session management package for VoiceKhata Round 3."""

from .config import AuthConfig, get_auth_config
from .otp_provider import OtpDeliveryProvider, SimulatedDevOtpProvider, UnconfiguredProductionOtpProvider
from .router import create_auth_router, create_r3_shop_router
from .service import AuthService

__all__ = [
    "AuthConfig",
    "AuthService",
    "OtpDeliveryProvider",
    "SimulatedDevOtpProvider",
    "UnconfiguredProductionOtpProvider",
    "create_auth_router",
    "create_r3_shop_router",
    "get_auth_config",
]
