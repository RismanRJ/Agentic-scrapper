// Package jobs is the Go side of the Go<->Python Redis contract: building
// and enqueueing Celery protocol-v2 task messages, and the quota checks that
// gate whether a job gets enqueued at all.
//
// The one existing Go Celery library (gocelery) is unmaintained since 2020,
// speaks the old protocol-v1 flat message body (Celery 5.x defaults to v2),
// and pulls a retracted redigo version — so this hand-rolls the v2 envelope
// instead. It's a small, versioned, stable wire format:
// https://docs.celeryq.dev/en/stable/internals/protocol.html
package jobs

import (
	"context"
	"encoding/base64"
	"encoding/json"

	"github.com/google/uuid"
	"github.com/redis/go-redis/v9"
)

type celeryHeaders struct {
	Lang       string  `json:"lang"`
	Task       string  `json:"task"`
	ID         string  `json:"id"`
	RootID     string  `json:"root_id"`
	ParentID   *string `json:"parent_id"`
	Retries    int     `json:"retries"`
	ETA        *string `json:"eta"`
	Expires    *string `json:"expires"`
	ArgsRepr   string  `json:"argsrepr"`
	KwargsRepr string  `json:"kwargsrepr"`
}

type deliveryInfo struct {
	Exchange   string `json:"exchange"`
	RoutingKey string `json:"routing_key"`
}

type celeryProperties struct {
	CorrelationID string       `json:"correlation_id"`
	DeliveryMode  int          `json:"delivery_mode"`
	DeliveryInfo  deliveryInfo `json:"delivery_info"`
	Priority      int          `json:"priority"`
	BodyEncoding  string       `json:"body_encoding"`
	DeliveryTag   string       `json:"delivery_tag"`
}

type celeryEnvelope struct {
	Body            string           `json:"body"`
	ContentEncoding string           `json:"content-encoding"`
	ContentType     string           `json:"content-type"`
	Headers         celeryHeaders    `json:"headers"`
	Properties      celeryProperties `json:"properties"`
}

// EnqueueTask pushes a Celery protocol-v2 message onto the named Redis list.
// Kombu's redis transport uses the queue name directly as the list key and
// consumes via BRPOP, so LPUSH here is all that's needed on the producer
// side. Returns the generated task id.
func EnqueueTask(ctx context.Context, rdb *redis.Client, queue, taskName string, kwargs map[string]any) (string, error) {
	taskID := uuid.New().String()

	body, err := json.Marshal([]any{
		[]any{}, // args
		kwargs,
		map[string]any{"callbacks": nil, "errbacks": nil, "chain": nil, "chord": nil}, // embed
	})
	if err != nil {
		return "", err
	}

	kwargsRepr, err := json.Marshal(kwargs)
	if err != nil {
		return "", err
	}

	env := celeryEnvelope{
		Body:            base64.StdEncoding.EncodeToString(body),
		ContentEncoding: "utf-8",
		ContentType:     "application/json",
		Headers: celeryHeaders{
			Lang: "go", Task: taskName, ID: taskID, RootID: taskID,
			ArgsRepr: "()", KwargsRepr: string(kwargsRepr),
		},
		Properties: celeryProperties{
			CorrelationID: taskID,
			DeliveryMode:  2,
			DeliveryInfo:  deliveryInfo{Exchange: "", RoutingKey: queue},
			BodyEncoding:  "base64",
			DeliveryTag:   uuid.New().String(),
		},
	}

	payload, err := json.Marshal(env)
	if err != nil {
		return "", err
	}
	if err := rdb.LPush(ctx, queue, payload).Err(); err != nil {
		return "", err
	}
	return taskID, nil
}
