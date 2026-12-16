"""Site text: the words an Admin can change on the frontend's pages (model/site_content.py).

  GET /api/site-content   anyone. {"content": {key: text}, "fields": {key: most characters}}: the saved text, and
                          the keys the admin page may change. A page shows its own words for a key with no saved text.
  PUT /api/site-content   Admin. {"content": {key: text}}: keeps the changes (an empty text goes back to the page's
                          own words) and answers like GET. 400 names the key that can't be kept; 409 when the
                          saved file can't be read, which is then left as it is.
"""
from flask import Blueprint, current_app, g
from flask_restful import Api, Resource

from api.authorize import token_required
from api.request_body import json_object
from model import account_types, site_content

site_content_api = Blueprint('site_content_api', __name__, url_prefix='/api/site-content')
api = Api(site_content_api)


def _answer():
    return {'content': site_content.read(), 'fields': site_content.fields()}


class SiteContent(Resource):
    def get(self):
        return _answer()

    @token_required(account_types.admin_role())
    def put(self):
        body = json_object()
        try:
            changes = site_content.clean(body.get('content'))
        except site_content.SiteContentError as problem:
            return {'message': str(problem)}, 400
        try:
            site_content.save(changes)
        except site_content.SiteContentError as problem:  # the saved file can't be read, so it is not written over
            return {'message': str(problem)}, 409
        # %r quotes the uid, so a newline in it cannot forge a second log line; the text itself is not logged
        current_app.logger.info("AUDIT site content changed by uid=%r keys=%r", g.current_user.uid, sorted(changes))
        return _answer()


api.add_resource(SiteContent, '')
