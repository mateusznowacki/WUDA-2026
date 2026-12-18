import datetime
import logging

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from mysite.telemetry import OtelContextFilter, get_polls_instruments, get_tracer

from .models import Choice, Question


class QuestionModelTests(TestCase):

    def test_was_published_recently_with_future_question(self):
        """
        was_published_recently() returns False for questions whose pub_date
        is in the future.
        """
        time = timezone.now() + datetime.timedelta(days=30)
        future_question = Question(pub_date=time)
        self.assertIs(future_question.was_published_recently(), False)

    def test_was_published_recently_with_old_question(self):
        """
        was_published_recently() returns False for questions whose pub_date
        is older than 1 day.
        """
        time = timezone.now() - datetime.timedelta(days=1, seconds=1)
        old_question = Question(pub_date=time)
        self.assertIs(old_question.was_published_recently(), False)

    def test_was_published_recently_with_recent_question(self):
        """
        was_published_recently() returns True for questions whose pub_date
        is within the last day.
        """
        time = timezone.now() - datetime.timedelta(hours=23, minutes=59, seconds=59)
        recent_question = Question(pub_date=time)
        self.assertIs(recent_question.was_published_recently(), True)


def create_question(question_text, days):
    """
    Create a question with the given `question_text` and published the
    given number of `days` offset to now (negative for questions published
    in the past, positive for questions that have yet to be published).
    """
    time = timezone.now() + datetime.timedelta(days=days)
    return Question.objects.create(question_text=question_text, pub_date=time)


class QuestionIndexViewTests(TestCase):
    def test_no_questions(self):
        """
        If no questions exist, an appropriate message is displayed.
        """
        response = self.client.get(reverse('polls:index'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No polls are available.")
        self.assertQuerySetEqual(response.context['latest_question_list'], [])

    def test_past_question(self):
        """
        Questions with a pub_date in the past are displayed on the
        index page.
        """
        create_question(question_text="Past question.", days=-30)
        response = self.client.get(reverse('polls:index'))
        self.assertQuerySetEqual(
            response.context['latest_question_list'],
            ['<Question: Past question.>'],
            transform=repr,
        )

    def test_future_question(self):
        """
        Questions with a pub_date in the future aren't displayed on
        the index page.
        """
        create_question(question_text="Future question.", days=30)
        response = self.client.get(reverse('polls:index'))
        self.assertContains(response, "No polls are available.")
        self.assertQuerySetEqual(response.context['latest_question_list'], [])

    def test_future_question_and_past_question(self):
        """
        Even if both past and future questions exist, only past questions
        are displayed.
        """
        create_question(question_text="Past question.", days=-30)
        create_question(question_text="Future question.", days=30)
        response = self.client.get(reverse('polls:index'))
        self.assertQuerySetEqual(
            response.context['latest_question_list'],
            ['<Question: Past question.>'],
            transform=repr,
        )

    def test_two_past_questions(self):
        """
        The questions index page may display multiple questions.
        """
        create_question(question_text="Past question 1.", days=-30)
        create_question(question_text="Past question 2.", days=-5)
        response = self.client.get(reverse('polls:index'))
        self.assertQuerySetEqual(
            response.context['latest_question_list'],
            ['<Question: Past question 2.>', '<Question: Past question 1.>'],
            transform=repr,
        )


class QuestionDetailViewTests(TestCase):
    def test_future_question(self):
        """
        The detail view of a question with a pub_date in the future
        returns a 404 not found.
        """
        future_question = create_question(question_text='Future question.', days=5)
        url = reverse('polls:detail', args=(future_question.id,))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_past_question(self):
        """
        The detail view of a question with a pub_date in the past
        displays the question's text.
        """
        past_question = create_question(question_text='Past Question.', days=-5)
        url = reverse('polls:detail', args=(past_question.id,))
        response = self.client.get(url)
        self.assertContains(response, past_question.question_text)


class VoteViewTests(TestCase):
    def setUp(self):
        self.question = create_question(question_text="Favorite tool?", days=-1)
        self.choice = Choice.objects.create(question=self.question, choice_text="OpenTelemetry", votes=0)

    def test_valid_vote_increments_votes_and_redirects(self):
        url = reverse('polls:vote', args=(self.question.id,))
        with self.assertLogs('polls.views', level='INFO') as cm:
            response = self.client.post(url, {'choice': self.choice.id})
        self.assertRedirects(response, reverse('polls:results', args=(self.question.id,)))
        self.choice.refresh_from_db()
        self.assertEqual(self.choice.votes, 1)
        self.assertTrue(any("Vote recorded" in msg for msg in cm.output))

    def test_missing_choice_renders_error_and_logs_warning(self):
        url = reverse('polls:vote', args=(self.question.id,))
        with self.assertLogs('polls.views', level='WARNING') as cm:
            response = self.client.post(url, {})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "You didn&#x27;t select a choice.")
        self.assertTrue(any("Vote failed" in msg for msg in cm.output))

    def test_non_numeric_choice_renders_error_instead_of_500(self):
        url = reverse('polls:vote', args=(self.question.id,))
        with self.assertLogs('polls.views', level='WARNING'):
            response = self.client.post(url, {'choice': 'not-a-number'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "You didn&#x27;t select a choice.")

    def test_non_existent_choice_renders_error(self):
        url = reverse('polls:vote', args=(self.question.id,))
        with self.assertLogs('polls.views', level='WARNING'):
            response = self.client.post(url, {'choice': 999999})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "You didn&#x27;t select a choice.")

    def test_vote_for_missing_question_returns_404(self):
        url = reverse('polls:vote', args=(999999,))
        response = self.client.post(url, {'choice': self.choice.id})
        self.assertEqual(response.status_code, 404)


class TelemetryTests(TestCase):
    def test_otel_context_filter_sets_default_ids(self):
        record = logging.LogRecord(
            name='polls.views',
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg='hello',
            args=(),
            exc_info=None,
        )
        self.assertTrue(OtelContextFilter().filter(record))
        self.assertEqual(record.otelTraceID, '0')
        self.assertEqual(record.otelSpanID, '0')

    def test_lazy_instruments_and_tracer_are_usable(self):
        tracer = get_tracer()
        with tracer.start_as_current_span('test.span') as span:
            span.set_attribute('key', 'value')
        votes, errors, duration = get_polls_instruments()
        votes.add(1, {'question_id': '1'})
        errors.add(1)
        duration.record(0.01)
