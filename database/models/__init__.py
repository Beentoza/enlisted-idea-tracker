# Models are imported here so Base.metadata sees every table (create_all / autogenerate).
from database.models.Topics import Topic
from database.models.Posts import Post
from database.models.Users import User
from database.models.AuthorMonth import AuthorMonth
from database.models.AuthorPart import AuthorPart
from database.models.Suggestions import Suggestion
from database.models.SuggestionTranslations import SuggestionTranslation
from database.models.Updates import Update
from database.models.PatchNotes import PatchNote
from database.models.PatchBlocks import PatchBlock
from database.models.SuggestionPatchnote import SuggestionPatchnote
from database.models.SiteSettings import SiteSettings
from database.models.PageViews import PageView
from database.models.SuggestionCandidates import SuggestionCandidate
from database.models.PairVotes import PairVote
from database.models.UserMonthStats import user_month_stats
from database.models.SuggestionSimilarCandidates import SuggestionSimilarCandidate

__all__ = ["Topic", "Post", "User", "AuthorMonth",
           "AuthorPart", "Suggestion", "SuggestionTranslation", "Update", "PatchNote", "PatchBlock",
           "SuggestionPatchnote", "SiteSettings", "PageView", "SuggestionCandidate", "PairVote", "user_month_stats",
           "SuggestionSimilarCandidate"]
