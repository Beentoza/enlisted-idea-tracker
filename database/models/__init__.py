# Импортим модели тут, чтобы Base.metadata видел все таблицы (create_all / autogenerate).
from database.models.Topics import Topic
from database.models.Posts import Post
from database.models.Users import User
from database.models.PostTag import PostTag
from database.models.PostHostility import PostHostility
from database.models.AuthorMonth import AuthorMonth
from database.models.AuthorPart import AuthorPart
from database.models.ThemeSource import ThemeSource
from database.models.Suggestions import Suggestion
from database.models.Updates import Update
from database.models.PatchNotes import PatchNote
from database.models.PatchBlocks import PatchBlock
from database.models.SuggestionPatchnote import SuggestionPatchnote
from database.models.SiteSettings import SiteSettings
from database.models.PageViews import PageView
from database.models.SuggestionCandidates import SuggestionCandidate
from database.models.PairVotes import PairVote

__all__ = ["Topic", "Post", "User", "PostHostility", "AuthorMonth", "PostTag",
           "AuthorPart", "ThemeSource", "Suggestion", "Update", "PatchNote", "PatchBlock",
           "SuggestionPatchnote", "SiteSettings", "PageView", "SuggestionCandidate", "PairVote"]
