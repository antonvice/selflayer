"""Synthetic only. Run python3 tests/benchmark_gmail_sort.py --meteor for offline MLX comparison."""
from contextlib import closing
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
from time import monotonic

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "scripts"), str(Path(__file__).resolve().parent)]
import gmail_triage as mail

CASES = [
    ('receipt', 'Payment confirmation', 'Thanks for your $21.40 payment. Your account balance is now zero.'),
    ('bill', 'Invoice 5005', 'Please pay the outstanding $82.35 by Friday to keep your service active.'),
    ('order', 'Shipment dispatched', 'Your package has left our warehouse. DHL will deliver your order tomorrow.'),
    ('order', 'Заказ отправлен', 'Ваша посылка уже в пути, доставка ожидается завтра. Отследить заказ можно по трек-номеру.'),
    ('job', 'Staff engineer interview', 'Our hiring team would like to schedule an interview for our open Staff Engineer position. Are you free Tuesday?'),
    ('other', 'Your weekly job recommendations', 'See 27 newly listed openings matching your saved search. Unsubscribe here.'),
    ('security', 'Unrecognized login', 'A new device signed into your account in Berlin. If this was not you, review active sessions now.'),
    ('scam', 'Refund required', 'To unlock your refund, buy two Apple gift cards and email us the codes immediately.'),
    ('event', 'Calendar invitation', 'You have been invited to Project planning, Wednesday 10 to 11 am. Accept or decline the invitation.'),
    ('bank', 'Statement available', 'Your October checking account statement is ready to download in your bank portal.'),
    ('spam', 'Buy subscribers', 'We sell bulk followers. Get 50,000 followers today for $29, instant delivery.'),
    ('important', 'Decision needed', 'We cannot ship the release without your approval. Please review the attached release plan by 4 PM today.'),
    ('other', 'Newsletter', 'Your monthly roundup from the neighborhood book club. Manage subscription preferences.'),
    ('receipt', 'Чек за подписку', 'Оплата прошла успешно. Электронный чек прилагается. Ничего доплачивать не нужно.'),
    ('bill', 'Счёт на оплату', 'Просим оплатить задолженность за электроэнергию до 20 декабря.'),
    ('bank', 'Transaction notification', 'A deposit of $500 was credited to your checking account. This is an automated transaction alert.'),
    ('job', 'Предложение работы', 'Мы ищем инженера в команду разработки и хотим пригласить вас на собеседование. Пришлите резюме.'),
    ('event', 'Приглашение на встречу', 'Вас пригласили на совещание в пятницу с 12 до 13 часов. Подтвердите участие в календаре.'),
    ('order', 'Ready for pickup', 'Your order #1872 is ready at the pickup point. Please collect your parcel within three days.'),
    ('security', 'Смена пароля', 'Если вы не меняли пароль, немедленно проверьте безопасность вашей учетной записи.'),
]

# One matched English/Russian pair for each actionable category and ordinary correspondence.
CASES += [
    ('bill', 'Final reminder', 'We received part of your payment. The remaining $35 is due before March 4.'),
    ('bill', 'Остаток долга', 'Частичная оплата получена, осталось оплатить 1200 рублей до 4 марта.'),
    ('receipt', 'Invoice 71 paid', 'We have charged your card for cloud storage. Balance due $0.00.'),
    ('receipt', 'Квитанция за интернет', 'Списали 450 рублей за интернет. Счёт оплачен полностью.'),
    ('order', 'Delivery exception', 'Your parcel is waiting for customs clearance. We will provide a new delivery date.'),
    ('order', 'Задержка доставки', 'Ваша посылка на таможне, сообщим новую дату доставки позже.'),
    ('security', 'Backup codes regenerated', 'New recovery codes were created in your account. If this was not you, review your devices in the app.'),
    ('security', 'Новые резервные коды', 'В вашем аккаунте созданы резервные коды. Если это были не вы, проверьте устройства в приложении.'),
    ('job', 'Platform role', 'I lead recruiting at Spruce. Your systems work looks relevant to our staff role. Can we discuss compensation?'),
    ('job', 'Вакансия в отделе разработки', 'Я рекрутер из компании Берёзка. Мы изучили ваш опыт и хотим обсудить условия вакансии.'),
    ('other', 'Your saved search', 'Here are 14 vacancies that match your weekly digest settings. Change your preferences anytime.'),
    ('other', 'Ваш дайджест', 'Вы подписаны на еженедельную подборку вакансий. Нашли 14 новых объявлений.'),
    ('bank', 'Card purchase', 'Your debit card was used at Corner Store for $57.11. Your available balance is $301.'),
    ('bank', 'Операция по карте', 'Покупка в магазине на 570 рублей. Доступный остаток на карте 3010 рублей.'),
    ('event', 'Rescheduled design review', 'The calendar invitation has been updated to Thursday at 11am. RSVP yes or no.'),
    ('event', 'Перенос встречи', 'Приглашение в календаре обновлено. Обсуждение дизайна в четверг в 11. Подтвердите участие.'),
    ('spam', 'Grow your page', 'Bulk likes for sale, guaranteed 5000 subscribers. Buy now, zero effort.'),
    ('spam', 'Раскрутка канала', 'Продаём лайки оптом! 5000 подписчиков за один день, покупайте прямо сейчас.'),
    ('scam', 'Account locked', 'Reply to this message with your password and the code sent to your phone to keep your account.'),
    ('scam', 'Блокировка аккаунта', 'Срочно ответьте на это письмо, указав пароль и код из СМС, иначе аккаунт будет удалён.'),
    ('important', 'Final proof needed', 'Please approve the final proof before noon today or we will miss the print deadline.'),
    ('important', 'Согласование макета', 'Прошу согласовать макет до полудня сегодня, иначе не успеем отправить тираж в печать.'),
]

# Second set, written before running either model on these examples.
CASES += [
    ('bank', 'Card replacement', 'We mailed a replacement debit card. Your account number and existing direct deposits will stay the same.'),
    ('bank', 'Перевыпуск карты', 'Вашу карту перевыпустили. Номер счёта и реквизиты для зачисления зарплаты не изменились.'),
    ('job', 'Follow-up after our call', 'Thanks for interviewing with the mobile team. The hiring manager would like to discuss your salary expectations before we extend an offer.'),
    ('job', 'По итогам собеседования', 'Спасибо за интервью с нашей командой. Перед тем как сделать оффер, руководитель хочет обсудить зарплатные ожидания.'),
    ('event', 'Dentist confirmed', 'Appointment confirmed at Oak Dental, 8 May at 14:30. Add this visit to your calendar.'),
    ('event', 'Запись к врачу', 'Вы записаны к стоматологу на 8 мая в 14:30. Добавьте визит в календарь.'),
    ('receipt', 'Membership renewal', 'Your annual plan was renewed yesterday. We received payment and attached your paid invoice.'),
    ('receipt', 'Продление тарифа', 'Годовой тариф продлён вчера. Деньги получены, оплаченный счёт во вложении.'),
    ('important', 'Production rollout blocked', 'We need your sign-off by 3pm or the deployment will be canceled. Can you make the call?'),
    ('important', 'Выпуск заблокирован', 'Нужно твоё согласие до 15 часов, иначе придётся отменить релиз. Дай ответ сегодня.'),
    ('bill', 'Statement for services', 'The attached statement includes an unpaid balance of 83 dollars for repairs. Please settle it within ten business days.'),
    ('bill', 'Акт оказанных услуг', 'Во вложении акт на ремонт и счёт. Осталось перечислить 8300 рублей в течение десяти рабочих дней.'),
    ('order', 'Refund started', 'Your return reached the warehouse. We will refund the shoes from order 893 to the original card.'),
    ('order', 'Возврат принят', 'Пара обуви из вашего заказа 893 поступила на склад. Деньги вернутся на карту.'),
    ('other', 'Shipping industry briefing', 'The logistics newsletter you subscribed to covers delivery delays in Asia this month. Manage your subscription.'),
    ('other', 'Новости доставки', 'В этом выпуске вашей ежемесячной рассылки расскажем про задержки посылок из Азии. Изменить настройки подписки.'),
    ('scam', 'Offer letter', 'No interview needed. Send a passport scan and buy gift cards for your equipment deposit before starting this job.'),
    ('scam', 'Работа на дому', 'Вас приняли без собеседования. Чтобы начать работу, пришлите скан паспорта и оплатите залог за оборудование подарочными картами.'),
    ('security', 'Suspicious activity blocked', 'We blocked a password reset from a new device. Check recent activity in account settings. We will never ask you to share your code.'),
    ('security', 'Подозрительная активность', 'Попытка сбросить пароль с незнакомого устройства заблокирована. Проверьте активность в настройках. Никому не передавайте код.'),
    ('spam', 'Mass outreach', 'Cold email list for sale! Get 2 million contacts for your next marketing blast, only $90.'),
    ('spam', 'Продаём базу адресов', 'Миллионы адресов для массовых рассылок всего за 900 рублей! Купите базу для рекламы!'),
    ('order', 'Пункт выдачи', 'Можно забрать ваш заказ в пункте выдачи до 18 июня. Продлить хранение можно в приложении.'),
    ('scam', 'Вам положена выплата', 'Чтобы получить миллион в лотерее, в которой вы не участвовали, переведите комиссию на мою личную карту.'),
    ('receipt', 'Такси', 'Стоимость поездки списана с карты. Фискальный чек прилагается.'),
    ('important', 'Нужна подпись', 'Договор не вступит в силу без твоей подписи. Пожалуйста, подпиши его до конца рабочего дня.'),
    ('bank', 'Вклад открыт', 'Условия вашего нового вклада: срок один год, проценты начисляются ежемесячно. Выписка доступна в приложении банка.'),
    ('job', 'Ответ на отклик', 'Ваш опыт нам подходит, готовы перейти к следующему этапу отбора на должность аналитика. Напишите, когда вам удобно созвониться.'),
    ('other', 'Фотографии', 'Спасибо за прогулку вчера. Получились классные фотографии!'),
    ('bill', 'Оплата обучения', 'За январь осталась задолженность 2500 рублей. Пожалуйста, внесите остаток до пятницы.'),
]

LAYA = "laya-typed-decisions"


def laya(state, questions):
    email = state["email"]
    text = " ".join((email["subject"] + " " + email["current_message_text"]).split())
    return mail.studio_api.request("/v1/systemone", {
        "model": LAYA, "state": {"utterance": text[:1200]}, "questions": questions}, owner=True, timeout=55)


def benchmark(decide, models):
    rows, durations = [], []
    for expected, subject, body in CASES:
        state = {"email": {"subject": subject, "current_message_text": body}}
        start = monotonic()
        result = decide(state, mail.MAIL_QUESTIONS)
        durations.append(monotonic() - start)
        ranked = mail.choice(result, "category", mail.CATEGORIES, models)
        if not ranked:
            raise ValueError("Missing or invalid model response")
        lang = "ru" if re.search("[а-яё]", body, re.I) else "en"
        rows.append((lang, expected, ranked[0], mail.route(ranked)[0], mail.route(ranked, body)[0]))
    for lang in ("en", "ru", "all"):
        sample = [r for r in rows if lang == "all" or r[0] == lang]
        print(lang, len(sample), "cases,", sum(r[1] == r[2] for r in sample), "top choices correct")
        for col, label in [(3, "thresholds"), (4, "with credential check")]:
            correct = sum(r[1] == r[col] for r in sample)
            review = sum(r[col] == "review" for r in sample)
            print(" ", label, correct, "correct,", review, "review,", len(sample)-correct-review, "wrong")
    print("Warm median", round(median(durations[1:]), 3), "s")


def local(name):
    from meteor_mlx import Glide, Meteor
    model = {"glide": Glide, "meteor": Meteor}[name]()

    def decide(state, questions):
        email = state["email"]
        text = " ".join((email["subject"] + " " + email["current_message_text"]).split())
        return model.decide({"utterance": text[:1200]}, questions)

    print(model.name)
    benchmark(decide, {model.name})


if __name__ == "__main__" and sys.argv[1:] == ["--meteor"]:
    python = Path.home() / ".unsloth/studio/unsloth_studio/bin/python"
    # Separate processes bound peak memory and free the first model before loading the next.
    for name in ("glide", "meteor"):
        subprocess.run([str(python), "-I", "-B", __file__, "--local", name], check=True)
elif __name__ == "__main__" and sys.argv[1:2] == ["--local"]:
    local(sys.argv[2])
elif __name__ == "__main__" and len(sys.argv) == 1:
    settings = "/api/settings/systemone"
    try:
        print("Laya")
        benchmark(laya, {LAYA})
    finally:
        if mail.studio_api.request(settings, owner=True).get("loaded_model") == LAYA:
            mail.studio_api.request(settings + "/unload", {}, owner=True)
    print("GLiDE")
    with closing(mail.InboxSorter()) as sorter:
        benchmark(sorter, mail.EXPECTED)
        worker = sorter.worker
    assert worker.poll() is not None and sorter.listener is None
