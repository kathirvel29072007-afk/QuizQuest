const quizId = window.location.pathname.split("/").pop();

const titleElement = document.getElementById("quizTitle");
const timerElement = document.getElementById("quizTimer");
const messageElement = document.getElementById("quizMessage");
const questionsContainer = document.getElementById("questionsContainer");
const quizForm = document.getElementById("quizForm");
const submitButton = document.getElementById("submitButton");
const resultBox = document.getElementById("resultBox");

let questions = [];
let answers = {};
let attemptId = null;
let secondsLeft = 0;
let timerInterval = null;
let saving = false;
let submitted = false;

async function api(url, options = {}) {
    const response = await fetch(url, {
        credentials: "same-origin",
        headers: {
            "Content-Type": "application/json",
            ...(options.headers || {})
        },
        ...options
    });

    const data = await response.json();

    if (!response.ok) {
        throw new Error(data.error || data.message || "Something went wrong");
    }

    return data;
}

function showMessage(message, isError = false) {
    messageElement.textContent = message;
    messageElement.style.color = isError ? "red" : "green";
}

function renderQuestions() {
    questionsContainer.innerHTML = "";

    questions.forEach((question, index) => {
        const card = document.createElement("div");
        card.className = "question-card";

        const heading = document.createElement("h3");
        heading.textContent = `${index + 1}. ${question.question_text}`;
        card.appendChild(heading);

        ["a", "b", "c", "d"].forEach(option => {
            const optionText = question[`option_${option}`];

            const label = document.createElement("label");
            label.className = "answer-option";

            const radio = document.createElement("input");
            radio.type = "radio";
            radio.name = `question_${question.id}`;
            radio.value = option.toUpperCase();
            radio.checked = answers[question.id] === option.toUpperCase();

            radio.addEventListener("change", () => {
                answers[question.id] = option.toUpperCase();
                saveAnswers();
            });

            label.appendChild(radio);
            label.appendChild(document.createTextNode(" " + optionText));
            card.appendChild(label);
        });

        questionsContainer.appendChild(card);
    });
}

function updateTimer() {
    const minutes = Math.floor(secondsLeft / 60);
    const seconds = secondsLeft % 60;

    timerElement.textContent =
        `Time left: ${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;

    if (secondsLeft <= 0) {
        clearInterval(timerInterval);
        submitQuiz(true);
        return;
    }

    secondsLeft--;
}

function startTimer() {
    updateTimer();
    timerInterval = setInterval(updateTimer, 1000);
}

async function saveAnswers() {
    if (saving || submitted || !attemptId) return;

    saving = true;

    try {
        const response = await fetch(`/quizzes/${quizId}/autosave`, {
            method: "PUT",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ answers })
        });

        const data = await response.json();

        if (data.auto_submitted) {
            showResult(data.score, null, true);
        } else if (!response.ok) {
            showMessage(data.error || "Autosave failed", true);
        } else {
            showMessage("Answers saved");
        }
    } catch (error) {
        showMessage(error.message, true);
    } finally {
        saving = false;
    }
}

async function submitQuiz(automatic = false) {
    if (submitted || !attemptId) return;

    if (!automatic && !confirm("Are you sure you want to submit the quiz?")) {
        return;
    }

    submitButton.disabled = true;

    try {
        const data = await api(`/quizzes/${quizId}/submit`, {
            method: "POST",
            body: JSON.stringify({ answers })
        });

        showResult(data.score, data.total, data.auto_submitted);
    } catch (error) {
        showMessage(error.message, true);
        submitButton.disabled = false;
    }
}

function showResult(score, total, automatic) {
    if (submitted) return;

    submitted = true;
    clearInterval(timerInterval);

    quizForm.hidden = true;
    resultBox.hidden = false;

    document.getElementById("scoreText").textContent =
        total === null
            ? `Your score: ${score}`
            : `Your score: ${score} / ${total}`;

    showMessage(automatic ? "Time is up. Your answers were submitted automatically." : "Your quiz has been submitted.");
}

async function loadQuiz() {
    try {
        const stored = sessionStorage.getItem("activeQuiz");

if (!stored) {
    throw new Error("Quiz session not found. Please return to the dashboard and start again.");
}

const data = JSON.parse(stored);

attemptId = data.attemptId;
secondsLeft = Number(data.secondsLeft);
        questions = data.questions || [];

        if (!attemptId || !questions.length) {
            throw new Error("Quiz data is incomplete. Please start the quiz again.");
        }

        titleElement.textContent = "Quiz";
        renderQuestions();
        startTimer();
    } catch (error) {
        titleElement.textContent = "Unable to load quiz";
        showMessage(error.message, true);
        quizForm.hidden = true;
    }
}

quizForm.addEventListener("submit", event => {
    event.preventDefault();
    submitQuiz(false);
});

document.getElementById("dashboardButton").addEventListener("click", () => {
    window.location.href = "/student";
});

document.getElementById("logoutButton").addEventListener("click", async () => {
    try {
        await api("/logout", { method: "POST" });
        sessionStorage.clear();
        window.location.href = "/";
    } catch (error) {
        showMessage(error.message, true);
    }
});

loadQuiz();
