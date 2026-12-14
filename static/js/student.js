const quizList = document.getElementById("quizList");

async function api(url, options = {}) {
    const response = await fetch(url, {
        ...options,
        headers: {
            "Content-Type": "application/json",
            ...(options.headers || {})
        }
    });

    const data = await response.json();

    if (!response.ok) {
        throw new Error(data.error || "Something went wrong");
    }

    return data;
}

function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, char => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#039;"
    })[char]);
}

async function loadQuizzes() {
    try {
        const quizzes = await api("/quizzes");

        if (!quizzes.length) {
            quizList.textContent = "No published quizzes available.";
            return;
        }

        quizList.innerHTML = quizzes.map(quiz => `
            <article class="quiz-item">
                <h3>${escapeHTML(quiz.title)}</h3>
                <p class="item-meta">
                    Status: ${escapeHTML(quiz.status)}
                </p>
                <p class="item-meta">
                    Duration: ${escapeHTML(quiz.duration_minutes)} minutes
                </p>
                <p class="item-meta">
                    Starts: ${escapeHTML(new Date(quiz.start_time).toLocaleString())}
                </p>
                <button class="action-button"
                    ${quiz.status !== "open" ? "disabled" : ""}
                    onclick="startQuiz(${Number(quiz.id)})">
                    Start Quiz
                </button>
            </article>
        `).join("");
    } catch (error) {
        quizList.textContent = error.message;
    }
}

async function startQuiz(id) {
    try {
        const result = await api(`/quizzes/${id}/start`, {
            method: "POST"
        });

        sessionStorage.setItem("activeQuiz", JSON.stringify({
            quizId: id,
            attemptId: result.attempt_id,
            deadline: result.deadline,
            secondsLeft: result.seconds_left,
            questions: result.questions
        }));

        window.location.href = `/quiz/${id}`;
    } catch (error) {
        alert(error.message);
    }
}

document.getElementById("logoutButton").addEventListener("click", async () => {
    try {
        await api("/logout", { method: "POST" });
        window.location.href = "/";
    } catch (error) {
        alert(error.message);
    }
});

loadQuizzes();
