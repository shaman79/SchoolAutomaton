"""ORM models. Importing this package registers every table on ``Base.metadata``."""

from __future__ import annotations

from .activity import StudyTime
from .admin import AdminUser, AppSetting, GenerationUsage
from .bakalari import BakalariItem, BakalariLink
from .content import (
    AssetsRef,
    Concept,
    ConceptEdge,
    Item,
    ItemFsrsCard,
    Lesson,
    LessonConcept,
    LessonProgress,
    LessonSection,
    Misconception,
    SectionVisual,
)
from .family import Assignment, ParentLink, ParentMail
from .gamification import BadgeDefinition, ProfileBadge, SkillMastery, XpEvent
from .learning import LearningRequest, SanitizationAudit
from .profile import Profile, ProfileSettings, StreakState
from .quiz import Answer, Quiz, QuizAttempt, QuizQuestion
from .visual import VisualAsset

__all__ = [
    "StudyTime",
    "AdminUser",
    "AppSetting",
    "GenerationUsage",
    "BakalariItem",
    "BakalariLink",
    "AssetsRef",
    "Concept",
    "ConceptEdge",
    "Item",
    "ItemFsrsCard",
    "Lesson",
    "LessonConcept",
    "LessonProgress",
    "LessonSection",
    "Misconception",
    "SectionVisual",
    "Assignment",
    "ParentLink",
    "ParentMail",
    "BadgeDefinition",
    "ProfileBadge",
    "SkillMastery",
    "XpEvent",
    "LearningRequest",
    "SanitizationAudit",
    "Profile",
    "ProfileSettings",
    "StreakState",
    "Answer",
    "Quiz",
    "QuizAttempt",
    "QuizQuestion",
    "VisualAsset",
]
