from django.utils import translation


class UserLanguageMiddleware:
    """Apply the logged-in user's stored language (en default, id option).

    Runs after AuthenticationMiddleware. Anonymous users keep the
    LocaleMiddleware / LANGUAGE_CODE default (English).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            profile = getattr(user, "profile", None)
            if profile is not None and profile.language:
                translation.activate(profile.language)
                request.LANGUAGE_CODE = profile.language
        response = self.get_response(request)
        return response
