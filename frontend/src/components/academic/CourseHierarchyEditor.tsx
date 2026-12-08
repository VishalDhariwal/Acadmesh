import React, { useState } from "react";
import { ArrowDown, ArrowUp, ChevronRight, GitBranch, Plus, Trash2 } from "lucide-react";
import { api, ApiError } from "@/api/client";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select, Textarea } from "@/components/ui/input";
import type { CourseDetail, Topic } from "@/types/api";

interface Props {
  course: CourseDetail;
  canManage: boolean;
  onRefresh: () => Promise<void>;
}

export function CourseHierarchyEditor({ course, canManage, onRefresh }: Props) {
  const [error, setError] = useState<string | null>(null);
  const [unitTitle, setUnitTitle] = useState("");
  const [unitNumber, setUnitNumber] = useState("");
  const [unitDesc, setUnitDesc] = useState("");

  const [topicInputs, setTopicInputs] = useState<Record<string, string>>({});
  const [subtopicInputs, setSubtopicInputs] = useState<Record<string, string>>({});
  const [prereqSelections, setPrereqSelections] = useState<Record<string, string>>({});

  const allTopics: Topic[] = course.units.flatMap((u) => u.topics);

  const handleCreateUnit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.createUnit(course.id, {
        title: unitTitle,
        unit_number: unitNumber ? Number(unitNumber) : undefined,
        description: unitDesc || undefined,
      });
      setUnitTitle("");
      setUnitNumber("");
      setUnitDesc("");
      await onRefresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to add unit");
    }
  };

  const handleMoveUnit = async (index: number, direction: -1 | 1) => {
    const targetIdx = index + direction;
    if (targetIdx < 0 || targetIdx >= course.units.length) return;
    const ordered = [...course.units];
    const [moved] = ordered.splice(index, 1);
    ordered.splice(targetIdx, 0, moved);
    setError(null);
    try {
      await api.reorderUnits(
        course.id,
        ordered.map((u) => u.id),
      );
      await onRefresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to reorder units");
    }
  };

  const handleAddTopic = async (unitId: string) => {
    const title = (topicInputs[unitId] || "").trim();
    if (!title) return;
    setError(null);
    try {
      await api.createTopic(unitId, { title });
      setTopicInputs((prev) => ({ ...prev, [unitId]: "" }));
      await onRefresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create topic");
    }
  };

  const handleAddSubtopic = async (topicId: string) => {
    const title = (subtopicInputs[topicId] || "").trim();
    if (!title) return;
    setError(null);
    try {
      await api.createSubtopic(topicId, { title });
      setSubtopicInputs((prev) => ({ ...prev, [topicId]: "" }));
      await onRefresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create subtopic");
    }
  };

  const handleAddPrerequisite = async (topic: Topic) => {
    const prereqId = prereqSelections[topic.id];
    if (!prereqId) return;
    const existing = topic.prerequisites.map((p) => ({
      prerequisite_topic_id: p.prerequisite_topic_id,
      strength: p.strength,
    }));
    if (existing.some((p) => p.prerequisite_topic_id === prereqId)) return;
    setError(null);
    try {
      await api.setTopicPrerequisites(topic.id, [
        ...existing,
        { prerequisite_topic_id: prereqId, strength: "required" },
      ]);
      setPrereqSelections((prev) => ({ ...prev, [topic.id]: "" }));
      await onRefresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to link prerequisite");
    }
  };

  const handleRemovePrerequisite = async (topic: Topic, prereqId: string) => {
    setError(null);
    try {
      await api.setTopicPrerequisites(
        topic.id,
        topic.prerequisites
          .filter((p) => p.prerequisite_topic_id !== prereqId)
          .map((p) => ({
            prerequisite_topic_id: p.prerequisite_topic_id,
            strength: p.strength,
          })),
      );
      await onRefresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to remove prerequisite");
    }
  };

  return (
    <div className="space-y-6">
      {error && <Alert variant="destructive">{error}</Alert>}

      {canManage && (
        <Card>
          <CardHeader>
            <CardTitle>Add Course Unit</CardTitle>
            <CardDescription>
              Organize {course.code} into syllabus units (e.g. Unit 1: Finite Automata, Unit 3: Context-Free Grammars)
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleCreateUnit} className="grid gap-3 md:grid-cols-4 items-end">
              <div className="space-y-1">
                <Label>Unit #</Label>
                <Input
                  type="number"
                  min={1}
                  placeholder={String(course.units.length + 1)}
                  value={unitNumber}
                  onChange={(e) => setUnitNumber(e.target.value)}
                />
              </div>
              <div className="space-y-1 md:col-span-2">
                <Label>Unit Title</Label>
                <Input
                  required
                  placeholder="Context-Free Grammars"
                  value={unitTitle}
                  onChange={(e) => setUnitTitle(e.target.value)}
                />
              </div>
              <Button type="submit">
                <Plus className="h-4 w-4" /> Add Unit
              </Button>
              <div className="md:col-span-4 space-y-1">
                <Label>Description (Optional)</Label>
                <Textarea
                  placeholder="Brief syllabus coverage for this unit..."
                  value={unitDesc}
                  onChange={(e) => setUnitDesc(e.target.value)}
                />
              </div>
            </form>
          </CardContent>
        </Card>
      )}

      {course.units.length === 0 ? (
        <Card>
          <CardContent className="p-6 text-sm text-muted-foreground">
            No units defined for {course.title} yet. Add Unit 1 above to start building the academic tree.
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-4">
          {course.units.map((unit, idx) => (
            <Card key={unit.id}>
              <CardHeader className="pb-3 border-b border-border/70">
                <div className="flex items-start justify-between gap-4">
                  <div>
                    <div className="flex items-center gap-2">
                      <Badge variant="secondary">Unit {unit.unit_number ?? unit.sequence_order}</Badge>
                      <CardTitle>{unit.title}</CardTitle>
                    </div>
                    {unit.description && (
                      <CardDescription className="mt-1">{unit.description}</CardDescription>
                    )}
                  </div>
                  {canManage && (
                    <div className="flex items-center gap-1">
                      <Button
                        variant="ghost"
                        size="icon"
                        disabled={idx === 0}
                        onClick={() => handleMoveUnit(idx, -1)}
                        title="Move unit up"
                      >
                        <ArrowUp className="h-4 w-4" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        disabled={idx === course.units.length - 1}
                        onClick={() => handleMoveUnit(idx, 1)}
                        title="Move unit down"
                      >
                        <ArrowDown className="h-4 w-4" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={async () => {
                          await api.deleteUnit(unit.id);
                          await onRefresh();
                        }}
                        title="Delete unit"
                      >
                        <Trash2 className="h-4 w-4 text-destructive" />
                      </Button>
                    </div>
                  )}
                </div>
              </CardHeader>

              <CardContent className="pt-4 space-y-4">
                {canManage && (
                  <div className="flex gap-2">
                    <Input
                      placeholder="New topic title (e.g. DFA Minimization, Chomsky Normal Form)"
                      value={topicInputs[unit.id] || ""}
                      onChange={(e) =>
                        setTopicInputs((prev) => ({ ...prev, [unit.id]: e.target.value }))
                      }
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.preventDefault();
                          handleAddTopic(unit.id);
                        }
                      }}
                    />
                    <Button type="button" size="sm" onClick={() => handleAddTopic(unit.id)}>
                      <Plus className="h-3.5 w-3.5" /> Add Topic
                    </Button>
                  </div>
                )}

                {unit.topics.length === 0 ? (
                  <p className="text-xs text-muted-foreground">No topics in this unit yet.</p>
                ) : (
                  <div className="space-y-3">
                    {unit.topics.map((topic) => (
                      <div
                        key={topic.id}
                        className="rounded-md border border-border bg-muted/20 p-3.5 space-y-2.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-medium">{topic.title}</span>
                            {topic.difficulty_level && (
                              <Badge variant="outline">{topic.difficulty_level}</Badge>
                            )}
                          </div>
                          {canManage && (
                            <Button
                              variant="ghost"
                              size="icon"
                              onClick={async () => {
                                await api.deleteTopic(topic.id);
                                await onRefresh();
                              }}
                              title="Delete topic"
                            >
                              <Trash2 className="h-3.5 w-3.5 text-muted-foreground" />
                            </Button>
                          )}
                        </div>

                        {topic.prerequisites.length > 0 && (
                          <div className="flex flex-wrap items-center gap-1.5 text-xs">
                            <span className="inline-flex items-center gap-1 text-muted-foreground">
                              <GitBranch className="h-3 w-3" /> Prerequisites:
                            </span>
                            {topic.prerequisites.map((pr) => (
                              <Badge key={pr.prerequisite_topic_id} variant="outline" className="gap-1">
                                {pr.title}
                                {canManage && (
                                  <button
                                    type="button"
                                    className="ml-1 text-muted-foreground hover:text-destructive cursor-pointer"
                                    onClick={() =>
                                      handleRemovePrerequisite(topic, pr.prerequisite_topic_id)
                                    }
                                  >
                                    ×
                                  </button>
                                )}
                              </Badge>
                            ))}
                          </div>
                        )}

                        {canManage && allTopics.length > 1 && (
                          <div className="flex items-center gap-2">
                            <Select
                              className="h-8 text-xs max-w-xs"
                              value={prereqSelections[topic.id] || ""}
                              onChange={(e) =>
                                setPrereqSelections((prev) => ({
                                  ...prev,
                                  [topic.id]: e.target.value,
                                }))
                              }
                            >
                              <option value="">Link prerequisite topic...</option>
                              {allTopics
                                .filter((cand) => cand.id !== topic.id)
                                .map((cand) => (
                                  <option key={cand.id} value={cand.id}>
                                    {cand.title}
                                  </option>
                                ))}
                            </Select>
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              onClick={() => handleAddPrerequisite(topic)}
                            >
                              Link Prereq
                            </Button>
                          </div>
                        )}

                        <div className="pl-3 border-l-2 border-border space-y-1.5">
                          {topic.subtopics.map((st) => (
                            <div
                              key={st.id}
                              className="flex items-center justify-between text-xs text-muted-foreground"
                            >
                              <span className="flex items-center gap-1">
                                <ChevronRight className="h-3 w-3" /> {st.title}
                              </span>
                              {canManage && (
                                <button
                                  type="button"
                                  className="hover:text-destructive cursor-pointer"
                                  onClick={async () => {
                                    await api.deleteSubtopic(st.id);
                                    await onRefresh();
                                  }}
                                >
                                  Remove
                                </button>
                              )}
                            </div>
                          ))}
                          {canManage && (
                            <div className="flex gap-2 pt-1">
                              <Input
                                className="h-7 text-xs max-w-xs"
                                placeholder="Add subtopic (e.g. Chomsky Normal Form)"
                                value={subtopicInputs[topic.id] || ""}
                                onChange={(e) =>
                                  setSubtopicInputs((prev) => ({
                                    ...prev,
                                    [topic.id]: e.target.value,
                                  }))
                                }
                              />
                              <Button
                                type="button"
                                variant="secondary"
                                size="sm"
                                className="h-7 text-xs"
                                onClick={() => handleAddSubtopic(topic.id)}
                              >
                                + Subtopic
                              </Button>
                            </div>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
