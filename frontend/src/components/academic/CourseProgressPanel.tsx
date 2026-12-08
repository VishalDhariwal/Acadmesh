import React, { useEffect, useState } from "react";
import { Bookmark, CheckCircle2, Lock, Plus, Trash2 } from "lucide-react";
import { api, ApiError } from "@/api/client";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Select, Textarea } from "@/components/ui/input";
import type {
  CourseLearningProgress,
  NextTopicRecommendation,
  StudentNote,
  TopicDifficulty,
  TopicProgressStatus,
} from "@/types/api";

export function CourseProgressPanel({ courseId }: { courseId: string }) {
  const [progress, setProgress] = useState<CourseLearningProgress | null>(null);
  const [nextRec, setNextRec] = useState<NextTopicRecommendation | null>(null);
  const [notes, setNotes] = useState<StudentNote[]>([]);
  const [noteTitle, setNoteTitle] = useState("");
  const [noteBody, setNoteBody] = useState("");
  const [noteTopicId, setNoteTopicId] = useState("");
  const [error, setError] = useState<string | null>(null);

  const loadProgress = async () => {
    try {
      const [p, n, nt] = await Promise.all([
        api.getCourseProgress(courseId),
        api.getNextLearningTopic(courseId),
        api.listCourseNotes(courseId),
      ]);
      setProgress(p);
      setNextRec(n);
      setNotes(nt);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load learning progress");
    }
  };

  useEffect(() => {
    loadProgress();
  }, [courseId]);

  const handleCreateNote = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.createCourseNote(courseId, {
        title: noteTitle,
        content_md: noteBody,
        topic_id: noteTopicId || undefined,
      });
      setNoteTitle("");
      setNoteBody("");
      await loadProgress();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save private note");
    }
  };

  if (!progress) return null;

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader>
          <div className="flex items-center justify-between">
            <div>
              <CardTitle>My Learning Progress</CardTitle>
              <CardDescription>
                {progress.stats.completed}/{progress.stats.total_topics} completed ·{" "}
                {progress.stats.in_progress} in progress · {progress.stats.marked_for_revision} for
                revision
              </CardDescription>
            </div>
            {nextRec?.recommended_topic && (
              <Badge variant="success">Next: {nextRec.recommended_topic.title}</Badge>
            )}
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {error && <Alert variant="destructive">{error}</Alert>}
          {progress.topics.length === 0 ? (
            <p className="text-sm text-muted-foreground">No topics defined in this course yet.</p>
          ) : (
            <div className="divide-y divide-border text-sm">
              {progress.topics.map((t) => (
                <div key={t.topic_id} className="py-2.5 flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <span className="font-medium">{t.title}</span>
                    {t.unit_title && (
                      <span className="block text-xs text-muted-foreground">{t.unit_title}</span>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Select
                      className="h-7 text-xs w-28"
                      value={t.status}
                      onChange={async (e) => {
                        await api.updateTopicProgress(courseId, t.topic_id, {
                          status: e.target.value as TopicProgressStatus,
                          confirm_explicit: true,
                        });
                        await loadProgress();
                      }}
                    >
                      <option value="not_started">not_started</option>
                      <option value="in_progress">in_progress</option>
                      <option value="completed">completed</option>
                    </Select>
                    <Select
                      className="h-7 text-xs w-24"
                      value={t.difficulty || ""}
                      onChange={async (e) => {
                        if (!e.target.value) return;
                        await api.updateTopicProgress(courseId, t.topic_id, {
                          difficulty: e.target.value as TopicDifficulty,
                        });
                        await loadProgress();
                      }}
                    >
                      <option value="">difficulty</option>
                      <option value="easy">easy</option>
                      <option value="medium">medium</option>
                      <option value="hard">hard</option>
                    </Select>
                    <Button
                      type="button"
                      variant={t.marked_for_revision ? "default" : "outline"}
                      size="sm"
                      className="h-7 px-2 text-xs"
                      onClick={async () => {
                        await api.updateTopicProgress(courseId, t.topic_id, {
                          marked_for_revision: !t.marked_for_revision,
                        });
                        await loadProgress();
                      }}
                      title="Toggle revision flag"
                    >
                      <Bookmark className="h-3 w-3" />
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Lock className="h-4 w-4 text-muted-foreground" /> My Private Notes ({notes.length})
          </CardTitle>
          <CardDescription>Strictly private to your student account</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <form onSubmit={handleCreateNote} className="space-y-2.5">
            <div className="grid gap-2 sm:grid-cols-2">
              <Input
                required
                placeholder="Note title (e.g. DFA Table-Filling Shortcut)"
                value={noteTitle}
                onChange={(e) => setNoteTitle(e.target.value)}
              />
              <Select value={noteTopicId} onChange={(e) => setNoteTopicId(e.target.value)}>
                <option value="">General course note</option>
                {progress.topics.map((t) => (
                  <option key={t.topic_id} value={t.topic_id}>
                    {t.title}
                  </option>
                ))}
              </Select>
            </div>
            <Textarea
              required
              placeholder="Write your personal revision notes..."
              value={noteBody}
              onChange={(e) => setNoteBody(e.target.value)}
            />
            <Button type="submit" size="sm">
              <Plus className="h-3.5 w-3.5" /> Save Private Note
            </Button>
          </form>

          <div className="divide-y divide-border text-sm">
            {notes.map((n) => (
              <div key={n.id} className="py-2.5 flex items-start justify-between gap-2">
                <div>
                  <div className="font-medium flex items-center gap-1.5">
                    <CheckCircle2 className="h-3.5 w-3.5 text-primary shrink-0" />
                    {n.title}
                  </div>
                  <p className="text-xs text-muted-foreground whitespace-pre-wrap mt-1">
                    {n.content_md}
                  </p>
                </div>
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={async () => {
                    await api.deleteCourseNote(n.id);
                    await loadProgress();
                  }}
                >
                  <Trash2 className="h-3.5 w-3.5 text-destructive" />
                </Button>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
