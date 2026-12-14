const quizList = document.getElementById("quizList");
const studentList = document.getElementById("studentList");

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

function showMessage(id, message, success = false) {
    const element = document.getElementById(id);
    element.textContent = message;
    element.style.color = success ? "#16834a" : "#d13b4b";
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

function formatDate(value) {
    if (!value) return "Not available";
    return new Date(value).toLocaleString();
}

async function loadQuizzes() {
    try {
        const quizzes = await api("/quizzes");
const questionQuiz = document.getElementById("questionQuiz");

if (questionQuiz) {
    const selectedQuizId = questionQuiz.value;

    questionQuiz.innerHTML =
        '<option value="">Select a quiz</option>' +
        quizzes.map(quiz => `
            <option value="${Number(quiz.id)}">
                ${escapeHTML(quiz.title)}
            </option>
        `).join("");

    questionQuiz.value = selectedQuizId;
}
        document.getElementById("quizCount").textContent = quizzes.length;

        if (!quizzes.length) {
            quizList.textContent = "No quizzes created yet.";
            return;
        }

        quizList.innerHTML = quizzes.map(quiz => `
            <article class="quiz-item">
                <h3>${escapeHTML(quiz.title)}</h3>
                <p class="item-meta">
                    Status: ${escapeHTML(quiz.status)}
                    · Duration: ${escapeHTML(quiz.duration_minutes)} minutes
                </p>
                <p class="item-meta">
                    Starts: ${escapeHTML(formatDate(quiz.start_time))}
                </p>
                <p class="item-meta">
                    Ends: ${escapeHTML(formatDate(quiz.end_time))}
                </p>
                <button class="action-button"
                    onclick="togglePublish(${Number(quiz.id)}, ${Boolean(quiz.is_published)})">
                    ${quiz.is_published ? "Unpublish" : "Publish"}
                </button>
                <button class="action-button"
                    onclick="viewResults(${Number(quiz.id)})">
                    View Results
                </button>
            </article>
        `).join("");
    } catch (error) {
        quizList.textContent = error.message;
    }
}

async function togglePublish(id, published) {
    const action = published ? "unpublish" : "publish";

    if (!confirm(`Are you sure you want to ${action} this quiz?`)) return;

    try {
        await api(`/admin/quizzes/${id}/${action}`, {
            method: "POST"
        });
        await loadQuizzes();

    } catch (error) {
        alert(error.message);
    }
}


document.getElementById("addQuestionForm").addEventListener("submit", async event => {
    event.preventDefault();

    const form = new FormData(event.target);
    const quizId = Number(form.get("quiz_id"));

    const payload = {
        question_text: form.get("question_text").trim(),
        option_a: form.get("option_a").trim(),
        option_b: form.get("option_b").trim(),
        option_c: form.get("option_c").trim(),
        option_d: form.get("option_d").trim(),
        correct_option: form.get("correct_option"),
        points: Number(form.get("points"))
    };

    try {
        await api(`/admin/quizzes/${quizId}/questions`, {
            method: "POST",
            body: JSON.stringify(payload)
        });

        showMessage("questionMessage", "Question added successfully!", true);

        const selectedQuiz = quizId;
        event.target.reset();
        document.getElementById("questionQuiz").value = selectedQuiz;

    } catch (error) {
        showMessage("questionMessage", error.message);
    }
});

async function viewResults(id) {
    try {
        const results = await api(`/admin/quizzes/${id}/results`);

        const details = results.map(row =>
            `${row.username}: ${row.score ?? "Not submitted"}`
            + ` | Auto submitted: ${row.auto_submitted}`
        ).join("\n");

        alert(details || "No student attempts yet.");
    } catch (error) {
        alert(error.message);
    }
}

document.getElementById("createQuizForm").addEventListener("submit", async event => {
    event.preventDefault();

    const form = new FormData(event.target);

    const payload = {
        title: form.get("title").trim(),
        start_time: new Date(form.get("start_time")).toISOString(),
        end_time: new Date(form.get("end_time")).toISOString(),
        duration_minutes: Number(form.get("duration_minutes"))
    };

    try {
        await api("/admin/quizzes", {
            method: "POST",
            body: JSON.stringify(payload)
        });

        showMessage("quizMessage", "Quiz created successfully!", true);
        event.target.reset();
        await loadQuizzes();
    } catch (error) {
        showMessage("quizMessage", error.message);
    }
});

document.getElementById("createStudentForm").addEventListener("submit", async event => {
    event.preventDefault();

    const form = new FormData(event.target);

    const payload = {
        username: form.get("username").trim(),
        password: form.get("password")
    };

    try {
        await api("/admin/students", {
            method: "POST",
            body: JSON.stringify(payload)
        });

        showMessage("studentMessage", "Student created successfully!", true);
        event.target.reset();
        await loadStudents();
    } catch (error) {
        showMessage("studentMessage", error.message);
    }
});

async function loadStudents() {
    try {
        const students = await api("/admin/students");

        document.getElementById("studentCount").textContent = students.length;

        if (!students.length) {
            studentList.textContent = "No student accounts found.";
            return;
        }

        studentList.innerHTML = students.map(student => `
            <article class="student-item">
                <strong>${escapeHTML(student.username)}</strong>
                <p class="item-meta">
                    Account ID: ${Number(student.id)}
                </p>
                <button class="action-button"
                    onclick="resetStudentPassword(${Number(student.id)})">
                    Reset Password
                </button>
            </article>
        `).join("");
    } catch (error) {
        studentList.textContent = error.message;
    }
}

async function resetStudentPassword(id) {
    const password = prompt("Enter new password (minimum 8 characters):");

    if (password === null) return;

    if (password.length < 8) {
        alert("Password must contain at least 8 characters.");
        return;
    }

    try {
        await api(`/admin/students/${id}/reset-password`, {
            method: "POST",
            body: JSON.stringify({ password })
        });

        alert("Student password reset successfully.");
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
loadStudents();
